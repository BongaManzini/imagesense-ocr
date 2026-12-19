package com.imagesense

import kotlin.math.min

/**
 * Abstraction for secure session/API token storage.
 * On Android, backed by Android Keystore + EncryptedSharedPreferences.
 */
interface SecureTokenStore {
    fun saveToken(token: String)
    fun getToken(): String?
    fun clearToken()
}

class InMemoryTokenStore : SecureTokenStore {
    private var token: String? = null
    override fun saveToken(token: String) { this.token = token }
    override fun getToken(): String? = token
    override fun clearToken() { token = null }
}

enum class QueueStatus {
    PENDING,
    SYNCING,
    COMPLETED,
    FAILED_RETRY
}

data class OfflineBatchItem(
    val id: String,
    val localImagePath: String,
    val schemaId: String,
    val tableData: List<List<String>>,
    val status: QueueStatus = QueueStatus.PENDING,
    val attemptCount: Int = 0,
    val nextRetryAtEpochMs: Long = 0L,
    val lastError: String? = null,
    val createdAtEpochMs: Long = 0L
)

/**
 * Pure Kotlin state machine for offline-first Room + WorkManager batch sync.
 */
object OfflineQueueStateMachine {

    const val MAX_ATTEMPTS = 5
    private const val BASE_BACKOFF_MS = 5_000L
    private const val MAX_BACKOFF_MS = 300_000L

    fun computeBackoffMs(attemptCount: Int): Long {
        val shift = min(maxOf(0, attemptCount - 1), 10)
        return min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * (1L shl shift))
    }

    fun markSyncing(item: OfflineBatchItem): OfflineBatchItem =
        item.copy(status = QueueStatus.SYNCING, lastError = null)

    fun markCompleted(item: OfflineBatchItem): OfflineBatchItem =
        item.copy(status = QueueStatus.COMPLETED, lastError = null)

    fun markFailed(item: OfflineBatchItem, error: String, nowEpochMs: Long): OfflineBatchItem {
        val nextAttempt = item.attemptCount + 1
        val delay = computeBackoffMs(nextAttempt)
        return item.copy(
            status = QueueStatus.FAILED_RETRY,
            attemptCount = nextAttempt,
            nextRetryAtEpochMs = nowEpochMs + delay,
            lastError = error.take(200)
        )
    }

    fun isEligibleForSync(item: OfflineBatchItem, nowEpochMs: Long): Boolean =
        (item.status == QueueStatus.PENDING || item.status == QueueStatus.FAILED_RETRY) &&
            item.attemptCount < MAX_ATTEMPTS &&
            nowEpochMs >= item.nextRetryAtEpochMs

    fun isExpiredForPurge(createdAtEpochMs: Long, retentionHours: Double, nowEpochMs: Long): Boolean {
        val ttlMs = (retentionHours * 3600.0 * 1000.0).toLong()
        return (nowEpochMs - createdAtEpochMs) > ttlMs
    }
}
