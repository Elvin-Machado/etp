package com.team6.idp.data.remote.dto

import com.google.gson.annotations.SerializedName

data class BatchProcessDto(
    @SerializedName("documents") val documents: List<DocumentDto>? = null,
    @SerializedName("processed_count") val processedCount: Int? = null,
    @SerializedName("failed_count") val failedCount: Int? = null,
    @SerializedName("total_processing_time_ms") val totalProcessingTimeMs: Int? = null,
)

data class DocumentListDto(
    @SerializedName("items") val items: List<DocumentDto>? = null,
    @SerializedName("total") val total: Int? = null,
    @SerializedName("page") val page: Int? = null,
    @SerializedName("page_size") val pageSize: Int? = null,
    @SerializedName("pages") val pages: Int? = null,
)

data class DocumentDto(
    @SerializedName("id") val id: String? = null,
    @SerializedName("original_filename") val originalFilename: String? = null,
    @SerializedName("mime_type") val mimeType: String? = null,
    @SerializedName("file_size") val fileSize: Long? = null,
    @SerializedName("document_type") val documentType: String? = null,
    @SerializedName("classification_confidence") val classificationConfidence: Double? = null,
    @SerializedName("status") val status: String? = null,
    @SerializedName("processing_time_ms") val processingTimeMs: Int? = null,
    @SerializedName("page_count") val pageCount: Int? = null,
    @SerializedName("field_count") val fieldCount: Int? = null,
    @SerializedName("average_confidence") val averageConfidence: Double? = null,
    @SerializedName("file_url") val fileUrl: String? = null,
    @SerializedName("preview_url") val previewUrl: String? = null,
    @SerializedName("error_message") val errorMessage: String? = null,
    @SerializedName("review_notes") val reviewNotes: String? = null,
    @SerializedName("reviewed_by") val reviewedBy: String? = null,
    @SerializedName("created_at") val createdAt: String? = null,
    @SerializedName("updated_at") val updatedAt: String? = null,
    @SerializedName("reviewed_at") val reviewedAt: String? = null,
    @SerializedName("raw_text") val rawText: String? = null,
    @SerializedName("fields") val fields: List<ExtractedFieldDto>? = null,
    @SerializedName("validation") val validation: ValidationDto? = null,
    @SerializedName("validation_history") val validationHistory: List<ValidationDto>? = null,
)

data class ExtractedFieldDto(
    @SerializedName("field_name") val fieldName: String? = null,
    @SerializedName("value") val value: String? = null,
    @SerializedName("confidence") val confidence: Double? = null,
    @SerializedName("bbox") val bbox: List<Int>? = null,
    @SerializedName("page") val page: Int? = null,
    @SerializedName("source") val source: String? = null,
)

data class ValidationDto(
    @SerializedName("status") val status: String? = null,
    @SerializedName("is_valid") val isValid: Boolean? = null,
    @SerializedName("issues") val issues: List<ValidationIssueDto>? = null,
    @SerializedName("errors") val errors: List<String>? = null,
    @SerializedName("warnings") val warnings: List<String>? = null,
    @SerializedName("rules") val rules: List<ValidationRuleDto>? = null,
    @SerializedName("confidence_threshold") val confidenceThreshold: Double? = null,
    @SerializedName("validation_duration_ms") val validationDurationMs: Int? = null,
    @SerializedName("checked_at") val checkedAt: String? = null,
)

data class ValidationIssueDto(
    @SerializedName("severity") val severity: String? = null,
    @SerializedName("code") val code: String? = null,
    @SerializedName("field") val field: String? = null,
    @SerializedName("message") val message: String? = null,
)

data class ValidationRuleDto(
    @SerializedName("rule") val rule: String? = null,
    @SerializedName("passed") val passed: Boolean? = null,
    @SerializedName("message") val message: String? = null,
    @SerializedName("field") val field: String? = null,
)

data class MetricsDto(
    @SerializedName("total_documents") val totalDocuments: Int? = null,
    @SerializedName("total_processed") val totalProcessed: Int? = null,
    @SerializedName("verified_count") val verifiedCount: Int? = null,
    @SerializedName("auto_verified_count") val autoVerifiedCount: Int? = null,
    @SerializedName("human_verified_count") val humanVerifiedCount: Int? = null,
    @SerializedName("needs_review_count") val needsReviewCount: Int? = null,
    @SerializedName("failed_count") val failedCount: Int? = null,
    @SerializedName("processing_count") val processingCount: Int? = null,
    @SerializedName("verified_rate") val verifiedRate: Double? = null,
    @SerializedName("needs_review_rate") val needsReviewRate: Double? = null,
    @SerializedName("straight_through_processing_rate")
    val straightThroughProcessingRate: Double? = null,
    @SerializedName("avg_processing_time_ms") val avgProcessingTimeMs: Double? = null,
    @SerializedName("avg_field_confidence") val avgFieldConfidence: Double? = null,
    @SerializedName("total_fields_extracted") val totalFieldsExtracted: Int? = null,
    @SerializedName("fields_by_source") val fieldsBySource: Map<String, Int>? = null,
    @SerializedName("ai_field_accuracy") val aiFieldAccuracy: Double? = null,
    @SerializedName("reviewed_field_count") val reviewedFieldCount: Int? = null,
    @SerializedName("documents_by_type") val documentsByType: Map<String, Int>? = null,
    @SerializedName("manual_minutes_per_document") val manualMinutesPerDocument: Double? = null,
    @SerializedName("estimated_manual_minutes_saved")
    val estimatedManualMinutesSaved: Double? = null,
    @SerializedName("estimated_manual_hours_saved")
    val estimatedManualHoursSaved: Double? = null,
    @SerializedName("confidence_threshold") val confidenceThreshold: Double? = null,
    @SerializedName("generated_at") val generatedAt: String? = null,
)

data class ReviewRequestDto(
    @SerializedName("fields") val fields: List<FieldUpdateDto>,
    @SerializedName("reviewer") val reviewer: String? = null,
    @SerializedName("review_notes") val reviewNotes: String? = null,
    @SerializedName("document_type") val documentType: String? = null,
)

data class DocumentTypeUpdateDto(
    @SerializedName("document_type") val documentType: String,
)

data class FieldUpdateDto(
    @SerializedName("field_name") val fieldName: String,
    @SerializedName("value") val value: String,
    @SerializedName("confidence") val confidence: Double = 1.0,
)

data class SearchResponseDto(
    @SerializedName("query") val query: String? = null,
    @SerializedName("mode") val mode: String? = null,
    @SerializedName("total") val total: Int? = null,
    @SerializedName("items") val items: List<SearchResultDto>? = null,
)

data class SearchResultDto(
    @SerializedName("document") val document: DocumentDto? = null,
    @SerializedName("score") val score: Double? = null,
    @SerializedName("snippet") val snippet: String? = null,
    @SerializedName("matched_field") val matchedField: String? = null,
    @SerializedName("match_type") val matchType: String? = null,
    @SerializedName("key_fields") val keyFields: List<SearchFieldValueDto>? = null,
)

data class SearchFieldValueDto(
    @SerializedName("field_name") val fieldName: String? = null,
    @SerializedName("value") val value: String? = null,
)
