package com.imagesense.android

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.imagesense.AuditEngine
import com.imagesense.LlmValidator
import com.imagesense.PrivacyMode
import com.imagesense.QueueStatus
import com.imagesense.SchemaTemplates
import java.io.File
import java.util.concurrent.TimeUnit

@Entity(tableName = "offline_batches")
data class OfflineBatchEntity(
    @PrimaryKey val id: String,
    val localImagePath: String,
    val schemaId: String,
    val tableJson: String,
    val status: String,
    val attemptCount: Int,
    val nextRetryAtEpochMs: Long,
    val lastError: String?,
    val createdAtEpochMs: Long
)

@Dao
interface OfflineBatchDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(item: OfflineBatchEntity)

    @Query("SELECT * FROM offline_batches WHERE status IN ('PENDING', 'FAILED_RETRY') ORDER BY createdAtEpochMs ASC")
    suspend fun getPending(): List<OfflineBatchEntity>

    @Query("DELETE FROM offline_batches WHERE createdAtEpochMs < :cutoffEpochMs")
    suspend fun purgeOlderThan(cutoffEpochMs: Long)
}

@Database(entities = [OfflineBatchEntity::class], version = 1, exportSchema = false)
abstract class ImageSenseDatabase : RoomDatabase() {
    abstract fun batchDao(): OfflineBatchDao

    companion object {
        @Volatile private var instance: ImageSenseDatabase? = null

        fun get(context: Context): ImageSenseDatabase =
            instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    ImageSenseDatabase::class.java,
                    "imagesense_offline.db"
                ).build().also { instance = it }
            }
    }
}

/**
 * WorkManager worker that syncs queued batches to the authenticated ImageSense backend
 * when connectivity returns, using exponential backoff and respecting POPIA privacy mode.
 */
class SyncBatchWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        PrivateSlipStorage.purgeExpiredFiles(applicationContext)
        val dao = ImageSenseDatabase.get(applicationContext).batchDao()
        val tokenStore = AndroidKeystoreTokenStore(applicationContext)
        val pending = dao.getPending()

        var anyRetry = false
        for (entity in pending) {
            val table = LlmValidator.parseSimpleTableJson("{\"table_data\":${entity.tableJson}}") ?: continue
            val res = LlmValidator.refineTableWithLlm(
                tableData = table,
                schemaId = entity.schemaId,
                privacyMode = PrivacyMode.CLOUD_VLM_VIA_SERVER,
                backendBaseUrl = BuildConfig.BACKEND_BASE_URL,
                tokenStore = tokenStore
            )
            if (res.success && res.modelUsed.contains("Backend Proxy")) {
                dao.upsert(entity.copy(status = QueueStatus.COMPLETED.name, lastError = null))
            } else {
                anyRetry = true
                dao.upsert(
                    entity.copy(
                        status = QueueStatus.FAILED_RETRY.name,
                        attemptCount = entity.attemptCount + 1,
                        nextRetryAtEpochMs = System.currentTimeMillis() + 30_000L,
                        lastError = "Network or backend unavailable"
                    )
                )
            }
        }
        return if (anyRetry) Result.retry() else Result.success()
    }

    companion object {
        fun enqueue(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val req = OneTimeWorkRequestBuilder<SyncBatchWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context.applicationContext)
                .enqueueUniqueWork("imagesense_sync_queue", ExistingWorkPolicy.KEEP, req)
        }
    }
}

/**
 * Shares exported Sage Pastel / Xero / QuickBooks CSV files via Android FileProvider.
 */
object AndroidExportSharer {
    fun shareAccountingCsv(
        context: Context,
        tableData: List<List<String>>,
        format: String
    ) {
        val csvContent = when (format.lowercase()) {
            "xero" -> SchemaTemplates.exportXeroBillCsv(tableData)
            "qbo", "quickbooks" -> SchemaTemplates.exportQuickBooksCsv(tableData)
            else -> SchemaTemplates.exportSagePastelCsv(tableData)
        }
        val outFile = File(PrivateSlipStorage.exportsDir(context), "imagesense_${format}_${System.currentTimeMillis()}.csv")
        outFile.writeText(csvContent, Charsets.UTF_8)

        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", outFile)
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "text/csv"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(intent, "Share Accounting Export"))
    }
}
