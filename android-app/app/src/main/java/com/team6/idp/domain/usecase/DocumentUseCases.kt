package com.team6.idp.domain.usecase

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

class UploadDocumentsUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(
        files: List<PendingUpload>,
        onProgress: (Float) -> Unit,
    ): Result<DocumentBatch> = repository.uploadDocuments(files, onProgress)
}

class GetDocumentsUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(): Result<List<Document>> = repository.getDocuments()
}

class GetDocumentUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(id: String): Result<Document> = repository.getDocument(id)
}

class ReviewDocumentUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(
        id: String,
        fields: List<FieldEdit>,
        reviewer: String?,
        reviewNotes: String?,
    ): Result<Document> = repository.reviewDocument(id, fields, reviewer, reviewNotes)
}

class UpdateDocumentTypeUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(id: String, type: DocumentType): Result<Document> =
        repository.updateDocumentType(id, type)
}

class GetMetricsUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(): Result<Metrics> = repository.getMetrics()
}

class ExportDocumentUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(format: ExportFormat): Result<ExportedFile> =
        repository.downloadExport(format)
}

class SearchDocumentsUseCase(
    private val repository: DocumentRepository,
) {
    suspend operator fun invoke(query: String): Result<SearchResults> {
        val trimmed = query.trim()
        if (trimmed.isEmpty()) {
            return Result.success(SearchResults(query = "", semantic = false, items = emptyList()))
        }
        return repository.searchDocuments(trimmed)
    }
}
