package com.team6.idp.presentation.upload

import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.team6.idp.domain.model.PendingUpload
import com.team6.idp.domain.usecase.UploadDocumentsUseCase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale

data class UploadUiState(
    val pendingFiles: List<PendingUpload> = emptyList(),
    val isAddingFiles: Boolean = false,
    val isUploading: Boolean = false,
    val uploadProgress: Float = 0f,
    val indeterminateProgress: Boolean = false,
    val errorMessage: String? = null,
)

sealed interface UploadEvent {
    data class Completed(val documentCount: Int) : UploadEvent
}

class UploadViewModel(
    private val uploadDocuments: UploadDocumentsUseCase,
    private val contentResolver: ContentResolver,
) : ViewModel() {

    private val _uiState = MutableStateFlow(UploadUiState())
    val uiState: StateFlow<UploadUiState> = _uiState.asStateFlow()

    private val _events = Channel<UploadEvent>(Channel.BUFFERED)
    val events = _events.receiveAsFlow()

    fun addPickedUris(uris: List<Uri>) {
        if (uris.isEmpty()) return
        viewModelScope.launch {
            _uiState.update { it.copy(isAddingFiles = true, errorMessage = null) }
            val issues = mutableListOf<String>()
            val resolved = withContext(Dispatchers.IO) {
                uris.distinct().mapNotNull { uri -> resolveUri(uri, issues) }
            }

            _uiState.update { state ->
                val existing = state.pendingFiles.map { it.uri }.toSet()
                val fresh = resolved.filter { it.uri !in existing }
                val capacity = (MAX_BATCH_SIZE - state.pendingFiles.size).coerceAtLeast(0)
                val accepted = fresh.take(capacity)
                if (fresh.size > capacity) {
                    issues += "Only $MAX_BATCH_SIZE documents can be uploaded in one batch."
                }
                state.copy(
                    pendingFiles = state.pendingFiles + accepted,
                    isAddingFiles = false,
                    errorMessage = issues.distinct().joinToString(" ").takeIf { it.isNotBlank() },
                )
            }
        }
    }

    fun addCapturedFile(file: File) {
        if (!file.exists() || file.length() == 0L) {
            file.delete()
            showError("The camera returned an empty image. Try again.")
            return
        }
        if (file.length() > MAX_FILE_BYTES) {
            file.delete()
            showError("The captured image is larger than 25 MB.")
            return
        }
        _uiState.update { state ->
            if (state.pendingFiles.size >= MAX_BATCH_SIZE) {
                file.delete()
                state.copy(
                    errorMessage = "A batch can contain at most $MAX_BATCH_SIZE documents.",
                )
            } else {
                state.copy(
                    pendingFiles = state.pendingFiles + PendingUpload(
                        uri = Uri.fromFile(file).toString(),
                        displayName = file.name,
                        mimeType = "image/jpeg",
                        sizeBytes = file.length(),
                    ),
                    errorMessage = null,
                )
            }
        }
    }

    fun removeFile(file: PendingUpload) {
        deleteLocalCapture(file)
        _uiState.update { state ->
            state.copy(pendingFiles = state.pendingFiles.filterNot { it.uri == file.uri })
        }
    }

    fun clearError() {
        _uiState.update { it.copy(errorMessage = null) }
    }

    fun upload() {
        val state = _uiState.value
        if (state.pendingFiles.isEmpty() || state.isUploading) return

        viewModelScope.launch {
            val files = state.pendingFiles
            _uiState.update {
                it.copy(
                    isUploading = true,
                    uploadProgress = 0f,
                    indeterminateProgress = files.sumOf { file -> file.sizeBytes } <= 0L,
                    errorMessage = null,
                )
            }

            uploadDocuments(
                files = files,
                onProgress = { progress ->
                    _uiState.update {
                        it.copy(
                            uploadProgress = progress,
                            indeterminateProgress = false,
                        )
                    }
                },
            ).fold(
                onSuccess = { batch ->
                    files.forEach(::deleteLocalCapture)
                    _uiState.update {
                        it.copy(
                            pendingFiles = emptyList(),
                            isUploading = false,
                            uploadProgress = 1f,
                            indeterminateProgress = false,
                        )
                    }
                    _events.send(UploadEvent.Completed(batch.documents.size))
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isUploading = false,
                            indeterminateProgress = false,
                            errorMessage = error.message
                                ?: "Upload failed. Check the backend connection and try again.",
                        )
                    }
                },
            )
        }
    }

    private fun resolveUri(uri: Uri, issues: MutableList<String>): PendingUpload? {
        var displayName: String? = null
        var size = 0L
        runCatching {
            contentResolver.query(
                uri,
                arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
                null,
                null,
                null,
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (nameIndex >= 0 && !cursor.isNull(nameIndex)) {
                        displayName = cursor.getString(nameIndex)
                    }
                    if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) {
                        size = cursor.getLong(sizeIndex)
                    }
                }
            }
        }

        val name = displayName?.takeIf { it.isNotBlank() }
            ?: "document_${System.currentTimeMillis()}"
        val mimeType = normalizeMimeType(contentResolver.getType(uri), name)
        if (mimeType == null) {
            issues += "Skipped ${name.take(60)}: only PDF, JPG, and PNG files are supported."
            return null
        }
        if (size > MAX_FILE_BYTES) {
            issues += "Skipped ${name.take(60)}: files must be 25 MB or smaller."
            return null
        }

        return PendingUpload(
            uri = uri.toString(),
            displayName = name,
            mimeType = mimeType,
            sizeBytes = size.coerceAtLeast(0L),
        )
    }

    private fun normalizeMimeType(declared: String?, fileName: String): String? {
        val normalized = declared?.lowercase(Locale.US)?.let {
            when (it) {
                "image/jpg", "image/pjpeg" -> "image/jpeg"
                else -> it
            }
        }
        val allowed = setOf("application/pdf", "image/jpeg", "image/png")
        if (normalized != null && normalized in allowed) return normalized

        return when (fileName.substringAfterLast('.', "").lowercase(Locale.US)) {
            "pdf" -> "application/pdf"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            else -> null
        }
    }

    private fun deleteLocalCapture(file: PendingUpload) {
        val uri = Uri.parse(file.uri)
        if (uri.scheme == ContentResolver.SCHEME_FILE) {
            uri.path?.let { runCatching { File(it).delete() } }
        }
    }

    private fun showError(message: String) {
        _uiState.update { it.copy(errorMessage = message) }
    }

    override fun onCleared() {
        _uiState.value.pendingFiles.forEach(::deleteLocalCapture)
        super.onCleared()
    }

    companion object {
        const val MAX_BATCH_SIZE = 20
        const val MAX_FILE_BYTES = 25L * 1024L * 1024L
    }
}
