package com.team6.idp.presentation.review

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil.compose.SubcomposeAsyncImage
import coil.request.ImageRequest
import com.team6.idp.domain.model.Document
import com.team6.idp.domain.model.DocumentType
import com.team6.idp.domain.model.ValidationResult
import com.team6.idp.presentation.common.DocumentStatusChip
import com.team6.idp.presentation.common.DocumentTypeChip
import com.team6.idp.presentation.common.ErrorBanner
import com.team6.idp.presentation.common.IdpTopBar
import com.team6.idp.presentation.common.SectionHeading
import com.team6.idp.presentation.common.fieldLabel
import com.team6.idp.presentation.common.formatConfidence
import com.team6.idp.ui.theme.VerifiedGreen
import com.team6.idp.ui.theme.VerifiedGreenLight
import kotlinx.coroutines.delay

@Composable
fun ReviewScreen(
    viewModel: ReviewViewModel,
    onOpenSettings: () -> Unit,
    onBack: () -> Unit,
    onApproved: () -> Unit,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()

    LaunchedEffect(state.verified) {
        if (state.verified) {
            delay(900)
            onApproved()
        }
    }

    Scaffold(
        topBar = {
            IdpTopBar(
                title = "Review Document",
                onOpenSettings = onOpenSettings,
                onBack = onBack,
            )
        },
    ) { innerPadding ->
        when {
            state.isLoading && state.document == null -> {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                    contentAlignment = Alignment.Center,
                ) {
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        CircularProgressIndicator()
                        Text(
                            "Loading document and preview…",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }

            state.document == null -> {
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding)
                        .padding(24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    if (state.errorMessage != null) {
                        ErrorBanner(message = state.errorMessage.orEmpty())
                    } else {
                        Text("Document unavailable", style = MaterialTheme.typography.titleMedium)
                    }
                    TextButton(onClick = viewModel::load) {
                        Text("Retry")
                    }
                }
            }

            else -> {
                val document = state.document
                requireNotNull(document)
                ReviewContent(
                    state = state,
                    document = document,
                    onFieldChange = viewModel::updateField,
                    onApprove = viewModel::approveAndVerify,
                    onTypeChange = viewModel::changeDocumentType,
                    onDismissError = viewModel::clearMessages,
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                )
            }
        }
    }
}

@Composable
private fun ReviewContent(
    state: ReviewUiState,
    document: Document,
    onFieldChange: (Int, String) -> Unit,
    onApprove: () -> Unit,
    onTypeChange: (DocumentType) -> Unit,
    onDismissError: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val threshold = document.validation?.confidenceThreshold ?: 0.85
    val validation = document.validation

    LazyColumn(
        modifier = modifier,
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 28.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            DocumentPreview(document)
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.Top,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    Text(
                        text = document.originalFilename,
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = "${document.pageCount} " +
                            (if (document.pageCount == 1) "page" else "pages") +
                            " • ${state.editableFields.size} extracted fields",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        DocumentTypeChip(document.documentType)
                        DocumentStatusChip(document.status)
                    }
                }
                Text(
                    text = "${document.processingTimeMs ?: 0} ms",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        item {
            DocumentTypeSelector(
                current = document.documentType,
                confidence = document.classificationConfidence,
                threshold = threshold,
                enabled = !state.isChangingType && !state.isSaving,
                onSelect = onTypeChange,
            )
        }

        if (state.errorMessage != null) {
            item {
                ErrorBanner(
                    message = state.errorMessage.orEmpty(),
                    onDismiss = onDismissError,
                )
            }
        }

        if (state.successMessage != null || state.verified) {
            item {
                SuccessBanner(
                    message = state.successMessage ?: "Document approved and verified.",
                )
            }
        }

        if (validation != null && (validation.errors.isNotEmpty() || validation.warnings.isNotEmpty())) {
            item {
                ValidationAlerts(validation)
            }
        }

        item {
            SectionHeading(title = "Extracted Fields")
        }

        if (state.editableFields.isEmpty()) {
            item {
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f),
                ) {
                    Text(
                        text = "No fields were extracted. Review the validation alerts or retry processing.",
                        modifier = Modifier.padding(16.dp),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        }

        itemsIndexed(
            items = state.editableFields,
            key = { _, field -> field.fieldName },
        ) { index, field ->
            val lowConfidence = field.confidence < threshold
            val hasIssue = validation?.issues.orEmpty().any { issue ->
                issue.field.equals(field.fieldName, ignoreCase = true)
            }
            val highlight = lowConfidence || hasIssue

            OutlinedTextField(
                value = field.value,
                onValueChange = { onFieldChange(index, it) },
                modifier = Modifier.fillMaxWidth(),
                label = { Text(fieldLabel(field.fieldName)) },
                singleLine = false,
                minLines = 1,
                shape = RoundedCornerShape(14.dp),
                supportingText = {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "Confidence ${formatConfidence(field.confidence)} • ${field.source}",
                            color = if (lowConfidence) {
                                MaterialTheme.colorScheme.tertiary
                            } else {
                                MaterialTheme.colorScheme.onSurfaceVariant
                            },
                        )
                        if (hasIssue) {
                            Icon(
                                Icons.Outlined.WarningAmber,
                                contentDescription = null,
                                modifier = Modifier.size(14.dp),
                                tint = MaterialTheme.colorScheme.tertiary,
                            )
                            Text(
                                "Validation alert",
                                color = MaterialTheme.colorScheme.tertiary,
                            )
                        }
                    }
                },
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = if (highlight) {
                        MaterialTheme.colorScheme.tertiary
                    } else {
                        MaterialTheme.colorScheme.primary
                    },
                    unfocusedBorderColor = if (highlight) {
                        MaterialTheme.colorScheme.tertiary.copy(alpha = 0.8f)
                    } else {
                        MaterialTheme.colorScheme.outlineVariant
                    },
                    focusedLabelColor = if (highlight) {
                        MaterialTheme.colorScheme.tertiary
                    } else {
                        MaterialTheme.colorScheme.primary
                    },
                    cursorColor = MaterialTheme.colorScheme.primary,
                ),
            )
        }

        item {
            Text(
                text = "Approving confirms the document type and submits every value " +
                    "as a human-verified field (confidence 1.0), then re-runs the " +
                    "backend validation rules. The document only becomes VERIFIED " +
                    "when all rules pass.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        item {
            Button(
                onClick = onApprove,
                enabled = state.editableFields.isNotEmpty() && !state.isSaving,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(54.dp),
                shape = RoundedCornerShape(16.dp),
            ) {
                if (state.isSaving) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(20.dp),
                        strokeWidth = 2.dp,
                        color = MaterialTheme.colorScheme.onPrimary,
                    )
                    Spacer(Modifier.size(10.dp))
                    Text("Validating…")
                } else {
                    Icon(Icons.Filled.CheckCircle, contentDescription = null)
                    Spacer(Modifier.size(10.dp))
                    Text("Approve & Verify")
                }
            }
        }
    }
}

@Composable
private fun DocumentTypeSelector(
    current: DocumentType,
    confidence: Double?,
    threshold: Double,
    enabled: Boolean,
    onSelect: (DocumentType) -> Unit,
) {
    val uncertain = (confidence ?: 0.0) < threshold
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            text = "Document type",
            style = MaterialTheme.typography.labelLarge,
        )
        Text(
            text = if (uncertain) {
                "The AI is unsure about the type (confidence ${formatConfidence(confidence ?: 0.0)}). " +
                    "Select the correct type: its fields will be shown for review."
            } else {
                "Detected with confidence ${formatConfidence(confidence ?: 0.0)}. Tap another type to correct it."
            },
            style = MaterialTheme.typography.bodySmall,
            color = if (uncertain) {
                MaterialTheme.colorScheme.tertiary
            } else {
                MaterialTheme.colorScheme.onSurfaceVariant
            },
        )
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            DocumentType.selectable.forEach { type ->
                FilterChip(
                    selected = type == current,
                    onClick = { onSelect(type) },
                    enabled = enabled,
                    label = { Text(type.displayName) },
                )
            }
        }
    }
}

@Composable
private fun DocumentPreview(document: Document) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f),
    ) {
        if (document.previewUrl.isNullOrBlank()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(240.dp),
                contentAlignment = Alignment.Center,
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(
                        Icons.Outlined.Description,
                        contentDescription = null,
                        modifier = Modifier.size(40.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        "No preview available",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        } else {
            SubcomposeAsyncImage(
                model = ImageRequest.Builder(androidx.compose.ui.platform.LocalContext.current)
                    .data(document.previewUrl)
                    .crossfade(true)
                    .build(),
                contentDescription = "Preprocessed preview of ${document.originalFilename}",
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(300.dp),
                loading = {
                    Box(
                        modifier = Modifier.fillMaxSize(),
                        contentAlignment = Alignment.Center,
                    ) {
                        CircularProgressIndicator()
                    }
                },
                error = {
                    Box(
                        modifier = Modifier.fillMaxSize(),
                        contentAlignment = Alignment.Center,
                    ) {
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Icon(
                                Icons.Outlined.Description,
                                contentDescription = null,
                                modifier = Modifier.size(36.dp),
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Text(
                                "Preview could not be loaded",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                },
            )
        }
    }
}

@Composable
private fun ValidationAlerts(validation: ValidationResult) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionHeading(title = "Validation Alerts")
        validation.errors.forEach { message ->
            AlertCard(
                message = message,
                isError = true,
            )
        }
        validation.warnings.forEach { message ->
            AlertCard(
                message = message,
                isError = false,
            )
        }
        if (validation.issues.isEmpty() && validation.errors.isEmpty()) {
            Text(
                text = "Validation passed with no alerts.",
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun AlertCard(
    message: String,
    isError: Boolean,
) {
    val container = if (isError) {
        MaterialTheme.colorScheme.errorContainer
    } else {
        MaterialTheme.colorScheme.tertiaryContainer
    }
    val content = if (isError) {
        MaterialTheme.colorScheme.onErrorContainer
    } else {
        MaterialTheme.colorScheme.onTertiaryContainer
    }
    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = container,
        contentColor = content,
        shape = RoundedCornerShape(14.dp),
    ) {
        Row(
            modifier = Modifier.padding(14.dp),
            verticalAlignment = Alignment.Top,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(
                imageVector = if (isError) {
                    Icons.Outlined.ErrorOutline
                } else {
                    Icons.Outlined.WarningAmber
                },
                contentDescription = null,
                modifier = Modifier.size(20.dp),
            )
            Text(
                text = message,
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun SuccessBanner(message: String) {
    val color = if (androidx.compose.foundation.isSystemInDarkTheme()) {
        VerifiedGreenLight
    } else {
        VerifiedGreen
    }
    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = color.copy(alpha = 0.16f),
        contentColor = color,
        shape = RoundedCornerShape(14.dp),
    ) {
        Row(
            modifier = Modifier.padding(14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(Icons.Filled.CheckCircle, contentDescription = null)
            Text(
                text = message,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
            )
        }
    }
}
