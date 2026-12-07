package com.team6.idp.domain.repository

import com.team6.idp.domain.model.Document
import com.team6.idp.domain.model.DocumentBatch
import com.team6.idp.domain.model.DocumentType
import com.team6.idp.domain.model.ExportFormat
import com.team6.idp.domain.model.ExportedFile
import com.team6.idp.domain.model.FieldEdit
import com.team6.idp.domain.model.Metrics
import com.team6.idp.domain.model.PendingUpload
import com.team6.idp.domain.model.SearchResults

interface DocumentRepository {
    suspend fun uploadDocuments(
        files: List<PendingUpload>,
        onProgress: (Float) -> Unit,
    ): Result<DocumentBatch>

    suspend fun getDocuments(): Result<List<Document>>

    suspend fun getDocument(id: String): Result<Document>

    suspend fun reviewDocument(
        id: String,
        fields: List<FieldEdit>,
        reviewer: String?,
        reviewNotes: String?,
    ): Result<Document>

    suspend fun updateDocumentType(id: String, type: DocumentType): Result<Document>

    suspend fun searchDocuments(query: String, limit: Int = 30): Result<SearchResults>

    suspend fun getMetrics(): Result<Metrics>

    suspend fun downloadExport(format: ExportFormat): Result<ExportedFile>
}
