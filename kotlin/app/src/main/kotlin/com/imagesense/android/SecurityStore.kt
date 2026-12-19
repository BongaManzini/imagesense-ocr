package com.imagesense.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.exifinterface.media.ExifInterface
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.imagesense.OfflineQueueStateMachine
import com.imagesense.SecureTokenStore
import java.io.File
import java.io.FileOutputStream

/**
 * Android Keystore-backed token storage using EncryptedSharedPreferences.
 * Never stores session/API tokens in plain SharedPreferences.
 */
class AndroidKeystoreTokenStore(context: Context) : SecureTokenStore {

    private val masterKey = MasterKey.Builder(context.applicationContext)
        .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
        .build()

    private val prefs = EncryptedSharedPreferences.create(
        context.applicationContext,
        "imagesense_secure_prefs",
        masterKey,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    override fun saveToken(token: String) {
        prefs.edit().putString(KEY_AUTH_TOKEN, token).apply()
    }

    override fun getToken(): String? = prefs.getString(KEY_AUTH_TOKEN, null)

    override fun clearToken() {
        prefs.edit().remove(KEY_AUTH_TOKEN).apply()
    }

    companion object {
        private const val KEY_AUTH_TOKEN = "backend_session_token"
    }
}

/**
 * Manages app-private internal storage for captured slips (never public Gallery),
 * strips EXIF/GPS metadata before OCR/upload, and enforces POPIA TTL auto-purge.
 */
object PrivateSlipStorage {

    private const val SLIPS_DIR = "private_slips"
    private const val EXPORTS_DIR = "exports"

    fun slipsDir(context: Context): File =
        File(context.filesDir, SLIPS_DIR).apply { mkdirs() }

    fun exportsDir(context: Context): File =
        File(context.filesDir, EXPORTS_DIR).apply { mkdirs() }

    /**
     * Re-encodes captured image into app-private storage without EXIF/GPS metadata.
     */
    fun saveStrippedSlip(context: Context, rawFile: File, targetName: String): File {
        val dest = File(slipsDir(context), targetName)
        val bitmap = BitmapFactory.decodeFile(rawFile.absolutePath)
            ?: throw IllegalArgumentException("Unreadable image file")
        FileOutputStream(dest).use { out ->
            bitmap.compress(Bitmap.CompressFormat.JPEG, 92, out)
        }
        bitmap.recycle()

        // Explicitly scrub any residual EXIF tags
        runCatching {
            val exif = ExifInterface(dest.absolutePath)
            listOf(
                ExifInterface.TAG_GPS_LATITUDE,
                ExifInterface.TAG_GPS_LONGITUDE,
                ExifInterface.TAG_MAKE,
                ExifInterface.TAG_MODEL,
                ExifInterface.TAG_DATETIME
            ).forEach { tag -> exif.setAttribute(tag, null) }
            exif.saveAttributes()
        }
        return dest
    }

    /**
     * Purges expired private slips and exported files older than retentionHours.
     */
    fun purgeExpiredFiles(context: Context, retentionHours: Double = BuildConfig.RETENTION_HOURS): Int {
        val now = System.currentTimeMillis()
        var deleted = 0
        listOf(slipsDir(context), exportsDir(context)).forEach { dir ->
            dir.listFiles()?.forEach { file ->
                if (OfflineQueueStateMachine.isExpiredForPurge(file.lastModified(), retentionHours, now)) {
                    if (file.delete()) deleted++
                }
            }
        }
        return deleted
    }
}
