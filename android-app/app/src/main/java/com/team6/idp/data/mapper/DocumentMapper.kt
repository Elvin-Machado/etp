package com.team6.idp.data.mapper

import com.team6.idp.data.remote.dto.BatchProcessDto
import com.team6.idp.data.remote.dto.DocumentDto
import com.team6.idp.data.remote.dto.ExtractedFieldDto
import com.team6.idp.data.remote.dto.MetricsDto
import com.team6.idp.data.remote.dto.SearchResponseDto
import com.team6.idp.data.remote.dto.ValidationDto
import com.team6.idp.data.remote.dto.ValidationIssueDto
import com.team6.idp.data.remote.dto.ValidationRuleDto
import com.team6.idp.domain.model.Document
import com.team6.idp.domain.model.DocumentBatch
import com.team6.idp.domain.model.DocumentStatus
import com.team6.idp.domain.model.DocumentType
import com.team6.idp.domain.model.ExtractedField
import com.team6.idp.domain.model.IssueSeverity
import com.team6.idp.domain.model.Metrics
import com.team6.idp.domain.model.SearchMatchType
import com.team6.idp.domain.model.SearchResult
import com.team6.idp.domain.model.SearchResults
import com.team6.idp.domain.model.ValidationIssue
import com.team6.idp.domain.model.ValidationResult
import com.team6.idp.domain.model.ValidationRule
import com.team6.idp.domain.repository.SettingsRepository

fun DocumentDto.toDomain(settings: SettingsRepository): Document? {
    val documentId = id?.takeIf { it.isNotBlank() } ?: return null
    return Document(
        id = documentId,
        originalFilename = originalFilename ?: "Untitled document",
        mimeType = mimeType,
        fileSize = fileSize ?: 0L,
        documentType = DocumentType.fromApi(documentType),
        classificationConfidence = classificationConfidence,
        status = DocumentStatus.fromApi(status),
        processingTimeMs = processingTimeMs,
        pageCount = pageCount ?: 0,
        fieldCount = fieldCount ?: fields?.size ?: 0,
        averageConfidence = averageConfidence,
        fileUrl = settings.resolveServerPath(fileUrl),
        previewUrl = settings.resolveServerPath(previewUrl),
        errorMessage = errorMessage,
        reviewNotes = reviewNotes,
        reviewedBy = reviewedBy,
        createdAt = createdAt,
        updatedAt = updatedAt,
        reviewedAt = reviewedAt,
        rawText = rawText,
        fields = fields.orEmpty().mapNotNull { it.toDomain() },
        validation = validation?.toDomain(status),
        validationHistory = validationHistory.orEmpty().mapNotNull {
            it.toDomain(status)
        },
    )
}

fun BatchProcessDto.toDomain(settings: SettingsRepository): DocumentBatch {
    val mapped = documents.orEmpty().mapNotNull { it.toDomain(settings) }
    return DocumentBatch(
        documents = mapped,
        processedCount = processedCount
            ?: mapped.count { it.status != DocumentStatus.FAILED },
        failedCount = failedCount ?: mapped.count { it.status == DocumentStatus.FAILED },
        totalProcessingTimeMs = totalProcessingTimeMs ?: 0,
    )
}

private fun ExtractedFieldDto.toDomain(): ExtractedField? {
    val name = fieldName?.takeIf { it.isNotBlank() } ?: return null
    return ExtractedField(
        fieldName = name,
        value = value.orEmpty(),
        confidence = (confidence ?: 0.0).coerceIn(0.0, 1.0),
        bbox = bbox,
        page = page ?: 1,
        source = source ?: "UNKNOWN",
    )
}

private fun ValidationDto.toDomain(fallbackStatus: String?): ValidationResult {
    val status = DocumentStatus.fromApi(status ?: fallbackStatus)
    return ValidationResult(
        status = status,
        isValid = isValid ?: (status == DocumentStatus.VERIFIED),
        issues = issues.orEmpty().mapNotNull { it.toDomain() },
        errors = errors.orEmpty(),
        warnings = warnings.orEmpty(),
        rules = rules.orEmpty().mapNotNull { it.toDomain() },
        confidenceThreshold = (confidenceThreshold ?: 0.85).coerceIn(0.0, 1.0),
        validationDurationMs = validationDurationMs,
    )
}

private fun ValidationIssueDto.toDomain(): ValidationIssue? {
    val message = message?.takeIf { it.isNotBlank() } ?: return null
    return ValidationIssue(
        severity = IssueSeverity.fromApi(severity),
        code = code ?: "UNKNOWN",
        field = field,
        message = message,
    )
}

private fun ValidationRuleDto.toDomain(): ValidationRule? {
    val ruleName = rule?.takeIf { it.isNotBlank() } ?: return null
    return ValidationRule(
        rule = ruleName,
        passed = passed ?: false,
        message = message.orEmpty(),
        field = field,
    )
}

fun MetricsDto.toDomain(): Metrics = Metrics(
    totalDocuments = totalDocuments ?: 0,
    totalProcessed = totalProcessed ?: 0,
    verifiedCount = verifiedCount ?: 0,
    autoVerifiedCount = autoVerifiedCount ?: 0,
    humanVerifiedCount = humanVerifiedCount ?: 0,
    needsReviewCount = needsReviewCount ?: 0,
    failedCount = failedCount ?: 0,
    processingCount = processingCount ?: 0,
    verifiedRate = verifiedRate ?: 0.0,
    needsReviewRate = needsReviewRate ?: 0.0,
    straightThroughProcessingRate = straightThroughProcessingRate ?: 0.0,
    avgProcessingTimeMs = avgProcessingTimeMs ?: 0.0,
    avgFieldConfidence = avgFieldConfidence ?: 0.0,
    totalFieldsExtracted = totalFieldsExtracted ?: 0,
    fieldsBySource = fieldsBySource.orEmpty(),
    aiFieldAccuracy = aiFieldAccuracy ?: 0.0,
    reviewedFieldCount = reviewedFieldCount ?: 0,
    documentsByType = documentsByType.orEmpty(),
    manualMinutesPerDocument = manualMinutesPerDocument ?: 0.0,
    estimatedManualMinutesSaved = estimatedManualMinutesSaved ?: 0.0,
    estimatedManualHoursSaved = estimatedManualHoursSaved ?: 0.0,
    confidenceThreshold = confidenceThreshold ?: 0.85,
)

fun SearchResponseDto.toDomain(query: String, settings: SettingsRepository): SearchResults =
    SearchResults(
        query = this.query ?: query,
        semantic = mode.equals("semantic", ignoreCase = true),
        items = items.orEmpty().mapNotNull { item ->
            val document = item.document?.toDomain(settings) ?: return@mapNotNull null
            SearchResult(
                document = document,
                score = item.score ?: 0.0,
                snippet = item.snippet.orEmpty(),
                matchedField = item.matchedField,
                matchType = SearchMatchType.fromApi(item.matchType),
                keyFields = item.keyFields.orEmpty().mapNotNull { field ->
                    val name = field.fieldName ?: return@mapNotNull null
                    val value = field.value?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
                    name to value
                },
            )
        },
    )
