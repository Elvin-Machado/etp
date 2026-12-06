package com.team6.idp.presentation.analytics

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.team6.idp.domain.model.ExportedFile
import com.team6.idp.domain.model.ExportFormat
import com.team6.idp.domain.model.Metrics
import com.team6.idp.domain.usecase.ExportDocumentUseCase
import com.team6.idp.domain.usecase.GetMetricsUseCase
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class AnalyticsUiState(
    val isLoading: Boolean = true,
    val metrics: Metrics? = null,
    val errorMessage: String? = null,
    val exporting: ExportFormat? = null,
)

sealed interface AnalyticsEvent {
    data class OpenExport(val file: ExportedFile) : AnalyticsEvent
    data class Message(val text: String) : AnalyticsEvent
}

class AnalyticsViewModel(
    private val getMetrics: GetMetricsUseCase,
    private val exportDocument: ExportDocumentUseCase,
) : ViewModel() {

    private val _uiState = MutableStateFlow(AnalyticsUiState())
    val uiState: StateFlow<AnalyticsUiState> = _uiState.asStateFlow()

    private val _events = Channel<AnalyticsEvent>(Channel.BUFFERED)
    val events = _events.receiveAsFlow()

    init {
        refresh()
    }

    fun refresh() {
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            getMetrics().fold(
                onSuccess = { metrics ->
                    _uiState.update {
                        it.copy(isLoading = false, metrics = metrics, errorMessage = null)
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message ?: "Could not load analytics.",
                        )
                    }
                },
            )
        }
    }

    fun export(format: ExportFormat) {
        if (_uiState.value.exporting != null) return
        viewModelScope.launch {
            _uiState.update { it.copy(exporting = format, errorMessage = null) }
            exportDocument(format).fold(
                onSuccess = { file ->
                    _uiState.update { it.copy(exporting = null) }
                    _events.send(AnalyticsEvent.OpenExport(file))
                },
                onFailure = { error ->
                    _uiState.update { it.copy(exporting = null) }
                    _events.send(
                        AnalyticsEvent.Message(
                            error.message ?: "Could not download the export.",
                        ),
                    )
                },
            )
        }
    }

    fun clearError() {
        _uiState.update { it.copy(errorMessage = null) }
    }
}
