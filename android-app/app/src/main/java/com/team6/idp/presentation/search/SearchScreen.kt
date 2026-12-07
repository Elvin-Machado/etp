package com.team6.idp.presentation.search

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.History
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.SearchOff
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.team6.idp.domain.model.DocumentStatus
import com.team6.idp.domain.model.SearchMatchType
import com.team6.idp.domain.model.SearchResult
import com.team6.idp.presentation.common.DocumentStatusChip
import com.team6.idp.presentation.common.DocumentTypeChip
import com.team6.idp.presentation.common.EmptyState
import com.team6.idp.presentation.common.ErrorBanner
import com.team6.idp.presentation.common.IdpTopBar
import com.team6.idp.presentation.common.fieldLabel
import com.team6.idp.presentation.common.humanReadableTimestamp

/** Example queries shown before the first search, to teach what works. */
private val exampleQueries = listOf("electrical", "medicine", "1960", "december 2026")

@Composable
fun SearchScreen(
    viewModel: SearchViewModel,
    onOpenSettings: () -> Unit,
    onDocumentClick: (String) -> Unit,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val focusManager = LocalFocusManager.current

    // Results may change after a review (values corrected), so refresh on return.
    LifecycleResumeEffect(viewModel) {
        viewModel.refresh()
        onPauseOrDispose { }
    }

    Scaffold(
        topBar = { IdpTopBar(title = "Search", onOpenSettings = onOpenSettings) },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(innerPadding),
        ) {
            OutlinedTextField(
                value = state.query,
                onValueChange = viewModel::onQueryChange,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                placeholder = { Text("Vendor, item, amount, date…") },
                leadingIcon = { Icon(Icons.Outlined.Search, contentDescription = null) },
                trailingIcon = {
                    when {
                        state.isSearching -> CircularProgressIndicator(
                            modifier = Modifier.size(20.dp),
                            strokeWidth = 2.dp,
                        )

                        state.query.isNotEmpty() -> IconButton(onClick = viewModel::clear) {
                            Icon(Icons.Outlined.Close, contentDescription = "Clear search")
                        }
                    }
                },
                singleLine = true,
                shape = RoundedCornerShape(28.dp),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(
                    onSearch = {
                        viewModel.searchNow()
                        focusManager.clearFocus()
                    },
                ),
            )

            if (state.errorMessage != null) {
                ErrorBanner(
                    message = state.errorMessage.orEmpty(),
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                    onDismiss = viewModel::clearError,
                )
            }

            when {
                state.searchedQuery == null -> SearchSuggestions(
                    recentQueries = state.recentQueries,
                    onPick = { query ->
                        viewModel.searchNow(query)
                        focusManager.clearFocus()
                    },
                )

                state.results.isEmpty() && !state.isSearching -> EmptyState(
                    icon = Icons.Outlined.SearchOff,
                    title = "No documents match “${state.searchedQuery}”",
                    message = "Try a vendor or customer name, an item, an invoice " +
                        "number, an amount like 1960, or a month like “december”.",
                    modifier = Modifier.padding(top = 32.dp),
                )

                else -> SearchResultList(
                    state = state,
                    onDocumentClick = onDocumentClick,
                )
            }
        }
    }
}

@Composable
private fun SearchSuggestions(
    recentQueries: List<String>,
    onPick: (String) -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = "Find any processed bill or form by typing a related word. " +
                "Search looks at vendor and customer names, items, invoice " +
                "numbers, amounts, dates and the full document text, and also " +
                "finds documents with a related meaning.",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (recentQueries.isNotEmpty()) {
            QueryChipRow(
                title = "Recent",
                queries = recentQueries,
                onPick = onPick,
                icon = { Icon(Icons.Outlined.History, null, Modifier.size(16.dp)) },
            )
        }
        QueryChipRow(
            title = "Try",
            queries = exampleQueries,
            onPick = onPick,
            icon = { Icon(Icons.Outlined.Search, null, Modifier.size(16.dp)) },
        )
    }
}

@Composable
private fun QueryChipRow(
    title: String,
    queries: List<String>,
    onPick: (String) -> Unit,
    icon: @Composable () -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = title,
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            queries.forEach { query ->
                AssistChip(
                    onClick = { onPick(query) },
                    label = { Text(query) },
                    leadingIcon = icon,
                )
            }
        }
    }
}

@Composable
private fun SearchResultList(
    state: SearchUiState,
    onDocumentClick: (String) -> Unit,
) {
    val exact = state.results.filter { it.matchType != SearchMatchType.RELATED }
    val related = state.results.filter { it.matchType == SearchMatchType.RELATED }
    val terms = remember(state.searchedQuery) { queryTerms(state.searchedQuery.orEmpty()) }

    LazyColumn(
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Text(
                text = "${state.results.size} result" +
                    (if (state.results.size == 1) "" else "s") +
                    if (state.semantic) " • smart search on" else " • keyword search",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        items(exact, key = { it.document.id }) { result ->
            SearchResultCard(result, terms, onClick = { onDocumentClick(result.document.id) })
        }
        if (related.isNotEmpty()) {
            item {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.padding(top = 8.dp),
                ) {
                    Icon(
                        Icons.Outlined.AutoAwesome,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp),
                        tint = MaterialTheme.colorScheme.primary,
                    )
                    Text(
                        text = if (exact.isEmpty()) {
                            "No exact matches. Related documents:"
                        } else {
                            "Related documents"
                        },
                        style = MaterialTheme.typography.titleSmall,
                    )
                }
            }
            items(related, key = { it.document.id }) { result ->
                SearchResultCard(result, terms, onClick = { onDocumentClick(result.document.id) })
            }
        }
    }
}

@Composable
private fun SearchResultCard(
    result: SearchResult,
    terms: List<String>,
    onClick: () -> Unit,
) {
    val document = result.document
    val canOpen = document.status != DocumentStatus.FAILED &&
        document.status != DocumentStatus.PROCESSING
    val fields = result.keyFields.toMap()
    val titleField = listOf("vendor_name", "customer_name").firstOrNull { it in fields }
    val title = titleField?.let { fields[it] } ?: document.originalFilename

    ElevatedCard(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(enabled = canOpen, onClick = onClick),
        shape = RoundedCornerShape(18.dp),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = highlight(title, terms),
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (canOpen) {
                    Icon(
                        Icons.AutoMirrored.Filled.KeyboardArrowRight,
                        contentDescription = "Open document",
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                DocumentTypeChip(document.documentType)
                DocumentStatusChip(document.status)
            }

            result.keyFields.filter { (name, _) -> name != titleField }.forEach { (name, value) ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = fieldLabel(name),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.weight(0.4f),
                    )
                    Text(
                        text = highlight(value, terms),
                        style = MaterialTheme.typography.bodyMedium,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(0.6f),
                    )
                }
            }

            MatchExplanation(result, terms)

            Text(
                text = "${document.originalFilename} • uploaded " +
                    humanReadableTimestamp(document.createdAt),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun MatchExplanation(result: SearchResult, terms: List<String>) {
    val where = result.matchedField?.let { "in ${fieldLabel(it)}" } ?: "in document text"
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        AssistChip(
            onClick = {},
            enabled = false,
            label = { Text("${result.matchType.label} $where") },
            leadingIcon = if (result.matchType == SearchMatchType.RELATED) {
                { Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(16.dp)) }
            } else {
                null
            },
            colors = AssistChipDefaults.assistChipColors(
                disabledLabelColor = MaterialTheme.colorScheme.primary,
                disabledLeadingIconContentColor = MaterialTheme.colorScheme.primary,
            ),
        )
        if (result.matchedField == null && result.snippet.isNotBlank()) {
            Text(
                text = highlight("“${result.snippet}”", terms),
                style = MaterialTheme.typography.bodySmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

private fun queryTerms(query: String): List<String> =
    query.lowercase()
        .split(Regex("[^\\p{L}\\p{N}]+"))
        .filter { it.length >= 2 }
        .distinct()

/** Bold every occurrence of a query word (or its prefix) in [text]. */
@Composable
private fun highlight(text: String, terms: List<String>): AnnotatedString {
    val style = SpanStyle(
        fontWeight = FontWeight.Bold,
        color = MaterialTheme.colorScheme.primary,
    )
    if (terms.isEmpty()) return AnnotatedString(text)
    val lower = text.lowercase()
    val marks = BooleanArray(text.length)
    terms.forEach { term ->
        var start = lower.indexOf(term)
        while (start >= 0) {
            for (index in start until minOf(text.length, start + term.length)) marks[index] = true
            start = lower.indexOf(term, start + term.length)
        }
    }
    return buildAnnotatedString {
        var index = 0
        while (index < text.length) {
            val bold = marks[index]
            var end = index
            while (end < text.length && marks[end] == bold) end++
            val chunk = text.substring(index, end)
            if (bold) withStyle(style) { append(chunk) } else append(chunk)
            index = end
        }
    }
}
