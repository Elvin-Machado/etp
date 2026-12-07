package com.team6.idp.data.repository

import android.content.ContentResolver
import android.net.Uri
import com.team6.idp.data.download.FileDownloader
import com.team6.idp.data.mapper.toDomain
import com.team6.idp.data.remote.ApiErrorParser
import com.team6.idp.data.remote.ApiProvider
import com.team6.idp.data.remote.ProgressRequestBody
import com.team6.idp.data.remote.dto.DocumentTypeUpdateDto
import com.team6.idp.data.remote.dto.FieldUpdateDto
import com.team6.idp.data.remote.dto.ReviewRequestDto
import com.team6.idp.domain.model.Document
import com.team6.idp.domain.model.DocumentBatch
import com.team6.idp.domain.model.DocumentType
import com.team6.idp.domain.model.ExportFormat
import com.team6.idp.domain.model.ExportedFile
import com.team6.idp.domain.model.FieldEdit
import com.team6.idp.domain.model.Metrics
import com.team6.idp.domain.model.PendingUpload
import com.team6.idp.domain.model.SearchResults
import com.team6.idp.domain.repository.DocumentRepository
import com.team6.idp.domain.repository.SettingsRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import retrofit2.HttpException
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.atomic.AtomicLong

class DocumentRepositoryImpl(
    private val apiProvider: ApiProvider,
    private val settingsRepository: SettingsRepository,
    private val fileDownloader: FileDownloader,
    private val contentResolver: ContentResolver,
    private val errorParser: ApiErrorParser,
) : DocumentRepository {

    override suspend fun uploadDocuments(
        files: List<PendingUpload>,
        onProgress: (Float) -> Unit,
    ): Result<DocumentBatch> {
        if (files.isEmpty()) {
            return Result.failure(IllegalArgumentException("Select at least one document"))
        }
        return safeCall {
            withContext(Dispatchers.IO) {
                val totalBytes = files.sumOf { it.sizeBytes.coerceAtLeast(0L) }
                val sentBytes = AtomicLong(0L)
                val parts = files.map { file ->
                    val body = ProgressRequestBody(
                        contentType = file.mimeType.toMediaTypeOrNull(),
                        sizeBytes = file.sizeBytes,
                        openStream = { openStream(file) },
                        onBytesWritten = { delta ->
                            val sent = sentBytes.addAndGet(delta)
                            if (totalBytes > 0L) {
                                onProgress(
                                    (sent.toDouble() / totalBytes.toDouble())
                                        .toFloat()
                                        .coerceIn(0f, 1f),
                                )
                            }
                        },
                    )
                    MultipartBody.Part.createFormData("files", file.displayName, body)
                }

                val response = apiProvider.api().processDocuments(parts)
                onProgress(1f)
                response.toDomain(settingsRepository)
            }
        }
    }

    override suspend fun getDocuments(): Result<List<Document>> = safeCall {
        withContext(Dispatchers.IO) {
            val documents = mutableListOf<Document>()
            var page = 1
            var lastPage = 1
            do {
                val response = apiProvider.api().listDocuments(
                    page = page,
                    pageSize = PAGE_SIZE,
                )
                documents += response.items.orEmpty()
                    .mapNotNull { it.toDomain(settingsRepository) }
                lastPage = response.pages ?: 0
                page += 1
            } while (page <= lastPage && page <= MAX_PAGES)

            documents
        }
    }

    override suspend fun getDocument(id: String): Result<Document> = safeCall {
        withContext(Dispatchers.IO) {
            apiProvider.api().getDocument(id).toDomain(settingsRepository)
                ?: throw IOException("The backend returned an invalid document")
        }
    }

    override suspend fun reviewDocument(
        id: String,
        fields: List<FieldEdit>,
        reviewer: String?,
        reviewNotes: String?,
    ): Result<Document> = safeCall {
        withContext(Dispatchers.IO) {
            val request = ReviewRequestDto(
                fields = fields.map {
                    FieldUpdateDto(
                        fieldName = it.fieldName,
                        value = it.value,
                        confidence = it.confidence,
                    )
                },
                reviewer = reviewer,
                reviewNotes = reviewNotes,
            )
            apiProvider.api().reviewDocument(id, request).toDomain(settingsRepository)
                ?: throw IOException("The backend returned an invalid reviewed document")
        }
    }

    override suspend fun updateDocumentType(
        id: String,
        type: DocumentType,
    ): Result<Document> = safeCall {
        withContext(Dispatchers.IO) {
            apiProvider.api()
                .updateDocumentType(id, DocumentTypeUpdateDto(documentType = type.apiValue))
                .toDomain(settingsRepository)
                ?: throw IOException("The backend returned an invalid document")
        }
    }

    override suspend fun searchDocuments(
        query: String,
        limit: Int,
    ): Result<SearchResults> = safeCall {
        withContext(Dispatchers.IO) {
            apiProvider.api()
                .searchDocuments(query = query, limit = limit)
                .toDomain(query, settingsRepository)
        }
    }

    override suspend fun getMetrics(): Result<Metrics> = safeCall {
        withContext(Dispatchers.IO) {
            apiProvider.api().getMetrics().toDomain()
        }
    }

    override suspend fun downloadExport(format: ExportFormat): Result<ExportedFile> = safeCall {
        fileDownloader.download(format)
    }

    private fun openStream(file: PendingUpload): InputStream {
        val uri = Uri.parse(file.uri)
        if (uri.scheme == ContentResolver.SCHEME_FILE) {
            val path = uri.path ?: throw IOException("Missing file path for ${file.displayName}")
            return File(path).inputStream()
        }
        return contentResolver.openInputStream(uri)
            ?: throw IOException("Could not open ${file.displayName}")
    }

    private suspend fun <T> safeCall(block: suspend () -> T): Result<T> = try {
        Result.success(block())
    } catch (exception: CancellationException) {
        throw exception
    } catch (exception: HttpException) {
        val detail = runCatching {
            exception.response()?.errorBody()?.string()
        }.getOrNull()?.let(errorParser::parse)
        val hint = if (exception.code() == 404) {
            " Check that the backend URL ends with /api/v1/."
        } else {
            ""
        }
        Result.failure(
            IOException(
                (detail ?: "Request failed with HTTP ${exception.code()}") + hint,
                exception,
            ),
        )
    } catch (exception: IOException) {
        Result.failure(
            IOException(
                exception.toUserMessage(settingsRepository.currentBaseUrl()),
                exception,
            ),
        )
    } catch (exception: Exception) {
        Result.failure(
            IOException(exception.message ?: "Unexpected network error", exception),
        )
    }

    private fun IOException.toUserMessage(baseUrl: String): String = when (this) {
        is SocketTimeoutException ->
            "The server at $baseUrl timed out. Processing large batches can take a while; try again."
        is UnknownHostException ->
            "Host not found. Check the backend URL in Settings and your Wi-Fi connection."
        is ConnectException ->
            "Could not connect to $baseUrl. Is the backend running and reachable on this network?"
        else -> message ?: "Could not reach $baseUrl. Check the backend URL in Settings."
    }

    private companion object {
        const val PAGE_SIZE = 100
        const val MAX_PAGES = 10
    }
}
