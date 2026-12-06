package com.team6.idp.data.download

import android.content.Context
import com.team6.idp.data.remote.ApiErrorParser
import com.team6.idp.domain.model.ExportedFile
import com.team6.idp.domain.model.ExportFormat
import com.team6.idp.domain.repository.SettingsRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.util.Locale

/**
 * Downloads report files with OkHttp into the app cache. Exports are exposed to
 * external viewers through the FileProvider declared in the manifest.
 */
class FileDownloader(
    private val client: OkHttpClient,
    private val settingsRepository: SettingsRepository,
    context: Context,
    private val errorParser: ApiErrorParser,
) {
    private val exportDirectory = File(context.cacheDir, EXPORT_DIRECTORY)

    suspend fun download(format: ExportFormat): ExportedFile = withContext(Dispatchers.IO) {
        val url = settingsRepository.currentBaseUrl() + format.endpoint
        val request = Request.Builder()
            .url(url)
            .get()
            .header("Accept", "*/*")
            .build()

        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                val detail = errorParser.parse(runCatching { response.body?.string() }.getOrNull())
                throw IOException(
                    detail ?: "Export failed with HTTP ${response.code} ${response.message}",
                )
            }

            val body = response.body ?: throw IOException("The server returned an empty body")
            if (!exportDirectory.exists() && !exportDirectory.mkdirs()) {
                throw IOException("Could not create the export cache directory")
            }

            exportDirectory.listFiles()
                ?.filter { it.extension.equals(format.extension, ignoreCase = true) }
                ?.forEach { it.delete() }

            val serverName = response.header("Content-Disposition")?.let(::extractFilename)
            val fileName = ensureExtension(sanitize(serverName) ?: fallbackName(format), format)
            val target = File(exportDirectory, fileName)
            val temporary = File(exportDirectory, "$fileName.part")

            try {
                body.byteStream().use { input ->
                    temporary.outputStream().use { output -> input.copyTo(output) }
                }
                if (temporary.length() == 0L) {
                    throw IOException("The server returned an empty ${format.label}")
                }
                if (!temporary.renameTo(target)) {
                    temporary.copyTo(target, overwrite = true)
                    temporary.delete()
                }
            } catch (exception: Exception) {
                temporary.delete()
                throw exception
            }

            ExportedFile(
                fileName = target.name,
                mimeType = format.mimeType,
                absolutePath = target.absolutePath,
                sizeBytes = target.length(),
            )
        }
    }

    private fun extractFilename(header: String): String? {
        val match = FILENAME_PATTERN.find(header) ?: return null
        return match.groupValues.getOrNull(1)
            ?.trim()
            ?.trim('"', '\'')
            ?.takeIf { it.isNotBlank() }
    }

    private fun sanitize(name: String?): String? = name
        ?.replace(UNSAFE_FILENAME, "_")
        ?.trim('.', '_')
        ?.take(MAX_FILENAME_LENGTH)
        ?.takeIf { it.isNotBlank() }

    private fun ensureExtension(name: String, format: ExportFormat): String {
        val suffix = ".${format.extension}"
        return if (name.endsWith(suffix, ignoreCase = true)) name else name + suffix
    }

    private fun fallbackName(format: ExportFormat): String = String.format(
        Locale.US,
        "idp_export_%d.%s",
        System.currentTimeMillis(),
        format.extension,
    )

    private companion object {
        const val EXPORT_DIRECTORY = "exports"
        const val MAX_FILENAME_LENGTH = 96
        val FILENAME_PATTERN = Regex(
            """filename\*?=(?:UTF-8'')?"?([^";\r\n]+)"?""",
            RegexOption.IGNORE_CASE,
        )
        val UNSAFE_FILENAME = Regex("[^A-Za-z0-9._-]")
    }
}
