package com.team6.idp.presentation.search

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.team6.idp.domain.model.SearchResult
import com.team6.idp.domain.usecase.SearchDocumentsUseCase
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SearchUiState(
    val query: String = "",
    val isSearching: Boolean = false,
    /** The query the current [results] belong to (null before any search). */
    val searchedQuery: String? = null,
    val results: List<SearchResult> = emptyList(),
    val semantic: Boolean = false,
    val recentQueries: List<String> = emptyList(),
    val errorMessage: String? = null,
)

/**
 * Search-as-you-type: each keystroke restarts a short debounce, so the
 * server is queried once the user pauses, and stale requests are cancelled.
 */
class SearchViewModel(
    private val searchDocuments: SearchDocumentsUseCase,
) : ViewModel() {

    private val _uiState = MutableStateFlow(SearchUiState())
    val uiState: StateFlow<SearchUiState> = _uiState.asStateFlow()
    private var searchJob: Job? = null

    fun onQueryChange(query: String) {
        _uiState.update { it.copy(query = query, errorMessage = null) }
        scheduleSearch(query, debounce = true)
    }

    /** Search immediately (keyboard search action, suggestion chip, retry). */
    fun searchNow(query: String = _uiState.value.query) {
        _uiState.update { it.copy(query = query, errorMessage = null) }
        scheduleSearch(query, debounce = false)
        addRecent(query)
    }

    fun clear() {
        searchJob?.cancel()
        _uiState.update {
            it.copy(
                query = "",
                isSearching = false,
                searchedQuery = null,
                results = emptyList(),
                errorMessage = null,
            )
        }
    }

    /** Re-run the current search, e.g. after returning from a review. */
    fun refresh() {
        val query = _uiState.value.searchedQuery ?: return
        scheduleSearch(query, debounce = false)
    }

    fun clearError() {
        _uiState.update { it.copy(errorMessage = null) }
    }

    private fun scheduleSearch(query: String, debounce: Boolean) {
        searchJob?.cancel()
        val trimmed = query.trim()
        if (trimmed.length < MIN_QUERY_LENGTH) {
            _uiState.update {
                it.copy(isSearching = false, searchedQuery = null, results = emptyList())
            }
            return
        }
        searchJob = viewModelScope.launch {
            if (debounce) delay(DEBOUNCE_MS)
            _uiState.update { it.copy(isSearching = true) }
            searchDocuments(trimmed).fold(
                onSuccess = { results ->
                    _uiState.update {
                        it.copy(
                            isSearching = false,
                            searchedQuery = trimmed,
                            results = results.items,
                            semantic = results.semantic,
                            errorMessage = null,
                        )
                    }
                    if (results.items.isNotEmpty()) addRecent(trimmed)
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isSearching = false,
                            errorMessage = error.message ?: "Search failed.",
                        )
                    }
                },
            )
        }
    }

    private fun addRecent(query: String) {
        val trimmed = query.trim()
        if (trimmed.length < MIN_QUERY_LENGTH) return
        _uiState.update { state ->
            val recent = listOf(trimmed) + state.recentQueries.filterNot {
                it.equals(trimmed, ignoreCase = true)
            }
            state.copy(recentQueries = recent.take(MAX_RECENT))
        }
    }

    private companion object {
        const val DEBOUNCE_MS = 350L
        const val MIN_QUERY_LENGTH = 2
        const val MAX_RECENT = 6
    }
}
