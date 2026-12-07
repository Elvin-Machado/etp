package com.team6.idp.domain.model

/**
 * Domain representation of a document returned by the IDP backend.
 *
 * Enums keep an [UNKNOWN] member so a newer backend cannot crash the client.
 */
enum class DocumentType(val apiValue: String) {
    INVOICE("INVOICE"),
    RECEIPT("RECEIPT"),
    APPLICATION_FORM("APPLICATION_FORM"),
    IDENTITY_DOC("IDENTITY_DOC"),
    UNKNOWN("UNKNOWN"),
    ;

    val shortLabel: String
        get() = when (this) {
            APPLICATION_FORM -> "FORM"
            IDENTITY_DOC -> "ID"
            else -> name
        }

    val displayName: String
        get() = when (this) {
            INVOICE -> "Invoice"
            RECEIPT -> "Receipt"
            APPLICATION_FORM -> "Application form"
            IDENTITY_DOC -> "Identity document"
            UNKNOWN -> "Unknown"
        }

    companion object {
        fun fromApi(value: String?): DocumentType =
            entries.firstOrNull { it.apiValue.equals(value, ignoreCase = true) } ?: UNKNOWN

        /** Types a reviewer can assign (excludes [UNKNOWN]). */
        val selectable: List<DocumentType>
            get() = entries.filter { it != UNKNOWN }
    }
}

enum class DocumentStatus(val apiValue: String) {
    PROCESSING("PROCESSING"),
    VERIFIED("VERIFIED"),
    NEEDS_REVIEW("NEEDS_REVIEW"),
    FAILED("FAILED"),
    UNKNOWN("UNKNOWN"),
    ;

    val requiresReview: Boolean
        get() = this == NEEDS_REVIEW

    companion object {
        fun fromApi(value: String?): DocumentStatus =
            entries.firstOrNull { it.apiValue.equals(value, ignoreCase = true) } ?: UNKNOWN
    }
}

enum class IssueSeverity {
    ERROR,
    WARNING,
    INFO,
    ;

    companion object {
        fun fromApi(value: String?): IssueSeverity = when (value?.lowercase()) {
            "error" -> ERROR
            "warning" -> WARNING
            else -> INFO
        }
    }
}

data class ExtractedField(
    val fieldName: String,
    val value: String,
    val confidence: Double,
    val bbox: List<Int>? = null,
    val page: Int = 1,
    val source: String = "UNKNOWN",
)

data class ValidationIssue(
    val severity: IssueSeverity,
    val code: String,
    val field: String?,
    val message: String,
)

data class ValidationRule(
    val rule: String,
    val passed: Boolean,
    val message: String,
    val field: String?,
)

data class ValidationResult(
    val status: DocumentStatus,
    val isValid: Boolean,
    val issues: List<ValidationIssue> = emptyList(),
    val errors: List<String> = emptyList(),
    val warnings: List<String> = emptyList(),
    val rules: List<ValidationRule> = emptyList(),
    val confidenceThreshold: Double = 0.85,
    val validationDurationMs: Int? = null,
)

data class Document(
    val id: String,
    val originalFilename: String,
    val mimeType: String? = null,
    val fileSize: Long = 0L,
    val documentType: DocumentType = DocumentType.UNKNOWN,
    val classificationConfidence: Double? = null,
    val status: DocumentStatus = DocumentStatus.UNKNOWN,
    val processingTimeMs: Int? = null,
    val pageCount: Int = 0,
    val fieldCount: Int = 0,
    val averageConfidence: Double? = null,
    val fileUrl: String? = null,
    val previewUrl: String? = null,
    val errorMessage: String? = null,
    val reviewNotes: String? = null,
    val reviewedBy: String? = null,
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val reviewedAt: String? = null,
    val rawText: String? = null,
    val fields: List<ExtractedField> = emptyList(),
    val validation: ValidationResult? = null,
    val validationHistory: List<ValidationResult> = emptyList(),
)

data class DocumentBatch(
    val documents: List<Document>,
    val processedCount: Int,
    val failedCount: Int,
    val totalProcessingTimeMs: Int,
)

data class Metrics(
    val totalDocuments: Int = 0,
    val totalProcessed: Int = 0,
    val verifiedCount: Int = 0,
    val autoVerifiedCount: Int = 0,
    val humanVerifiedCount: Int = 0,
    val needsReviewCount: Int = 0,
    val failedCount: Int = 0,
    val processingCount: Int = 0,
    val verifiedRate: Double = 0.0,
    val needsReviewRate: Double = 0.0,
    val straightThroughProcessingRate: Double = 0.0,
    val avgProcessingTimeMs: Double = 0.0,
    val avgFieldConfidence: Double = 0.0,
    val totalFieldsExtracted: Int = 0,
    val fieldsBySource: Map<String, Int> = emptyMap(),
    val aiFieldAccuracy: Double = 0.0,
    val reviewedFieldCount: Int = 0,
    val documentsByType: Map<String, Int> = emptyMap(),
    val manualMinutesPerDocument: Double = 0.0,
    val estimatedManualMinutesSaved: Double = 0.0,
    val estimatedManualHoursSaved: Double = 0.0,
    val confidenceThreshold: Double = 0.85,
)

/** A file staged locally before it is uploaded as multipart form data. */
data class PendingUpload(
    val uri: String,
    val displayName: String,
    val mimeType: String,
    val sizeBytes: Long,
)

data class FieldEdit(
    val fieldName: String,
    val value: String,
    val confidence: Double = 1.0,
)

data class ExportedFile(
    val fileName: String,
    val mimeType: String,
    val absolutePath: String,
    val sizeBytes: Long,
)

enum class ExportFormat(
    val endpoint: String,
    val mimeType: String,
    val extension: String,
    val label: String,
) {
    EXCEL(
        endpoint = "export/excel",
        mimeType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        extension = "xlsx",
        label = "Excel workbook",
    ),
    CSV(
        endpoint = "export/csv",
        mimeType = "text/csv",
        extension = "csv",
        label = "CSV file",
    ),
}

/** How a search result matched the query. */
enum class SearchMatchType(val label: String) {
    KEYWORD("Word match"),
    AMOUNT("Amount match"),
    DATE("Date match"),
    RELATED("Related"),
    ;

    companion object {
        fun fromApi(value: String?): SearchMatchType = when (value?.lowercase()) {
            "amount" -> AMOUNT
            "date" -> DATE
            "related", "semantic" -> RELATED
            else -> KEYWORD
        }
    }
}

data class SearchResult(
    val document: Document,
    val score: Double,
    val snippet: String,
    val matchedField: String?,
    val matchType: SearchMatchType,
    /** Field name to value, in the order the server lists them. */
    val keyFields: List<Pair<String, String>>,
)

data class SearchResults(
    val query: String,
    /** True when the server used meaning-based (semantic) matching. */
    val semantic: Boolean,
    val items: List<SearchResult>,
)
