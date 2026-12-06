package com.team6.idp.presentation.analytics

import android.content.ClipData
import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AccessTime
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.GridOn
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.team6.idp.domain.model.ExportFormat
import com.team6.idp.domain.model.ExportedFile
import com.team6.idp.domain.model.Metrics
import com.team6.idp.presentation.common.ErrorBanner
import com.team6.idp.presentation.common.IdpTopBar
import com.team6.idp.presentation.common.SectionHeading
import com.team6.idp.presentation.common.formatLatency
import com.team6.idp.presentation.common.formatPercent
import kotlinx.coroutines.flow.collect
import java.io.File
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun AnalyticsScreen(
    viewModel: AnalyticsViewModel,
    onOpenSettings: () -> Unit,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val snackbarHostState = remember { SnackbarHostState() }
    val context = androidx.compose.ui.platform.LocalContext.current

    LifecycleResumeEffect(viewModel) {
        viewModel.refresh()
        onPauseOrDispose { }
    }

    LaunchedEffect(viewModel) {
        viewModel.events.collect { event ->
            when (event) {
                is AnalyticsEvent.OpenExport -> {
                    if (!openExport(context, event.file)) {
                        snackbarHostState.showSnackbar(
                            "No installed app can open ${event.file.fileName}. " +
                                "Install a spreadsheet viewer or use the CSV export.",
                        )
                    }
                }

                is AnalyticsEvent.Message -> snackbarHostState.showSnackbar(event.text)
            }
        }
    }

    Scaffold(
        topBar = {
            IdpTopBar(
                title = "Analytics & Export",
                onOpenSettings = onOpenSettings,
                extraActions = {
                    IconButton(onClick = viewModel::refresh, enabled = !state.isLoading) {
                        Icon(Icons.Outlined.Refresh, contentDescription = "Refresh metrics")
                    }
                },
            )
        },
        snackbarHost = { SnackbarHost(snackbarHostState) },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            if (state.isLoading && state.metrics != null) {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
            }

            val metrics = state.metrics
            if (state.errorMessage != null) {
                ErrorBanner(
                    message = state.errorMessage.orEmpty(),
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                    onDismiss = viewModel::clearError,
                )
            }

            when {
                state.isLoading && metrics == null -> {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 80.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        CircularProgressIndicator()
                        Text(
                            "Loading operational metrics…",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                metrics == null -> {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(32.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text(
                            "Metrics are unavailable.",
                            style = MaterialTheme.typography.titleMedium,
                        )
                        TextButton(onClick = viewModel::refresh) {
                            Text("Retry")
                        }
                    }
                }

                else -> {
                    AnalyticsContent(
                        metrics = metrics,
                        exporting = state.exporting,
                        onExport = viewModel::export,
                    )
                }
            }
        }
    }
}

@Composable
private fun AnalyticsContent(
    metrics: Metrics,
    exporting: ExportFormat?,
    onExport: (ExportFormat) -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 28.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            SectionHeading(title = "Operational KPIs")
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.Description,
                    label = "Total documents",
                    value = metrics.totalDocuments.toString(),
                    detail = "${metrics.needsReviewCount} awaiting review",
                )
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.CheckCircle,
                    label = "Auto-verified",
                    value = formatPercent(metrics.straightThroughProcessingRate),
                    detail = "${metrics.autoVerifiedCount} with no human edits",
                )
            }
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.CheckCircle,
                    label = "Human-verified",
                    value = metrics.humanVerifiedCount.toString(),
                    detail = "${metrics.verifiedCount} verified in total",
                )
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.Description,
                    label = "AI field accuracy",
                    value = if (metrics.reviewedFieldCount > 0) {
                        formatPercent(metrics.aiFieldAccuracy)
                    } else {
                        "—"
                    },
                    detail = if (metrics.reviewedFieldCount > 0) {
                        "on ${metrics.reviewedFieldCount} reviewed fields"
                    } else {
                        "no reviewed documents yet"
                    },
                )
            }
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.AccessTime,
                    label = "Avg. latency",
                    value = formatLatency(metrics.avgProcessingTimeMs.roundToInt()),
                    detail = "${metrics.totalFieldsExtracted} fields extracted",
                )
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.Description,
                    label = "Extraction engine",
                    value = extractionEngineLabel(metrics.fieldsBySource),
                    detail = fieldsBySourceDetail(metrics.fieldsBySource),
                )
            }
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.Description,
                    label = "Avg. AI confidence",
                    value = formatPercent(metrics.avgFieldConfidence),
                    detail = "machine output, before review",
                )
                KpiCard(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Outlined.AccessTime,
                    label = "Manual time saved",
                    value = String.format(
                        Locale.US,
                        "%.1f h",
                        metrics.estimatedManualHoursSaved,
                    ),
                    detail = String.format(
                        Locale.US,
                        "%.0f min (only fields the AI got right)",
                        metrics.estimatedManualMinutesSaved,
                    ),
                )
            }
        }

        item {
            Spacer(Modifier.height(2.dp))
            SectionHeading(title = "Workflow Export")
        }

        item {
            Text(
                text = "Downloads use OkHttp, are stored in the app cache, and open through " +
                    "FileProvider in your device's spreadsheet viewer.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        item {
            ExportButton(
                title = "Export Consolidated Excel (.xlsx)",
                subtitle = "Styled workbook with verified documents and extracted fields",
                icon = Icons.Outlined.GridOn,
                isLoading = exporting == ExportFormat.EXCEL,
                enabled = exporting == null,
                onClick = { onExport(ExportFormat.EXCEL) },
            )
        }

        item {
            ExportButton(
                title = "Export CSV",
                subtitle = "UTF-8 comma-separated report for downstream automation",
                icon = Icons.Outlined.Description,
                isLoading = exporting == ExportFormat.CSV,
                enabled = exporting == null,
                primary = false,
                onClick = { onExport(ExportFormat.CSV) },
            )
        }

        item {
            Text(
                text = "Exports reflect the backend's verified-document report, including " +
                    "human corrections made on this device or anywhere else.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

private fun extractionEngineLabel(bySource: Map<String, Int>): String {
    val model = (bySource["LAYOUTLM"] ?: 0) + (bySource["ENSEMBLE"] ?: 0)
    val total = bySource.values.sum()
    return when {
        total == 0 -> "—"
        model == 0 -> "Rules only"
        else -> formatPercent(model.toDouble() / total) + " AI"
    }
}

private fun fieldsBySourceDetail(bySource: Map<String, Int>): String {
    if (bySource.isEmpty()) return "no fields yet"
    val names = mapOf(
        "ENSEMBLE" to "AI+rules agree",
        "LAYOUTLM" to "LayoutLMv3",
        "HEURISTIC" to "rules",
    )
    return bySource.entries
        .filter { it.key in names }
        .sortedByDescending { it.value }
        .joinToString(", ") { "${it.value} ${names[it.key]}" }
        .ifEmpty { "no fields yet" }
}

@Composable
private fun KpiCard(
    icon: ImageVector,
    label: String,
    value: String,
    detail: String,
    modifier: Modifier = Modifier,
) {
    ElevatedCard(
        modifier = modifier,
        shape = RoundedCornerShape(18.dp),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                modifier = Modifier.size(22.dp),
                tint = MaterialTheme.colorScheme.primary,
            )
            Text(
                text = value,
                style = MaterialTheme.typography.headlineSmall,
                fontSize = 25.sp,
                fontWeight = FontWeight.Bold,
            )
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                text = detail,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun ExportButton(
    title: String,
    subtitle: String,
    icon: ImageVector,
    isLoading: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
    primary: Boolean = true,
) {
    if (primary) {
        Button(
            onClick = onClick,
            enabled = enabled,
            modifier = Modifier
                .fillMaxWidth()
                .height(64.dp),
            shape = RoundedCornerShape(16.dp),
        ) {
            ExportButtonLabel(
                title = title,
                subtitle = subtitle,
                icon = icon,
                isLoading = isLoading,
                contentColor = MaterialTheme.colorScheme.onPrimary,
            )
        }
    } else {
        OutlinedButton(
            onClick = onClick,
            enabled = enabled,
            modifier = Modifier
                .fillMaxWidth()
                .height(64.dp),
            shape = RoundedCornerShape(16.dp),
        ) {
            ExportButtonLabel(
                title = title,
                subtitle = subtitle,
                icon = icon,
                isLoading = isLoading,
                contentColor = MaterialTheme.colorScheme.primary,
            )
        }
    }
}

@Composable
private fun ExportButtonLabel(
    title: String,
    subtitle: String,
    icon: ImageVector,
    isLoading: Boolean,
    contentColor: androidx.compose.ui.graphics.Color,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (isLoading) {
            CircularProgressIndicator(
                modifier = Modifier.size(22.dp),
                strokeWidth = 2.dp,
                color = contentColor,
            )
        } else {
            Icon(icon, contentDescription = null)
        }
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                style = MaterialTheme.typography.labelLarge,
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                text = subtitle,
                style = MaterialTheme.typography.labelSmall,
                color = contentColor.copy(alpha = 0.78f),
                maxLines = 2,
            )
        }
    }
}

private fun openExport(context: Context, file: ExportedFile): Boolean {
    val exported = File(file.absolutePath)
    if (!exported.exists()) return false
    return runCatching {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            exported,
        )
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, file.mimeType)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            clipData = ClipData.newRawUri(file.fileName, uri)
        }
        context.startActivity(intent)
    }.isSuccess
}
