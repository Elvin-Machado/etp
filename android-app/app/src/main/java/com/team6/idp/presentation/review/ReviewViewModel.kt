package com.team6.idp.presentation.review

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.team6.idp.domain.model.Document
import com.team6.idp.domain.model.DocumentStatus
import com.team6.idp.domain.model.DocumentType
import com.team6.idp.domain.model.FieldEdit
import com.team6.idp.domain.usecase.GetDocumentUseCase
import com.team6.idp.domain.usecase.ReviewDocumentUseCase
import com.team6.idp.domain.usecase.UpdateDocumentTypeUseCase
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class EditableFieldUi(
    val fieldName: String,
    val value: String,
    val confidence: Double,
    val page: Int,
    val source: String,
)

data class ReviewUiState(
    val isLoading: Boolean = true,
    val document: Document? = null,
    val editableFields: List<EditableFieldUi> = emptyList(),
    val isSaving: Boolean = false,
    val isChangingType: Boolean = false,
    val errorMessage: String? = null,
    val successMessage: String? = null,
    val verified: Boolean = false,
)

class ReviewViewModel(
    private val documentId: String,
    private val getDocument: GetDocumentUseCase,
    private val reviewDocument: ReviewDocumentUseCase,
    private val updateDocumentType: UpdateDocumentTypeUseCase,
) : ViewModel() {

    private val _uiState = MutableStateFlow(ReviewUiState())
    val uiState: StateFlow<ReviewUiState> = _uiState.asStateFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            _uiState.update {
                it.copy(isLoading = true, errorMessage = null, successMessage = null, verified = false)
            }
            getDocument(documentId).fold(
                onSuccess = { document ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            document = document,
                            editableFields = document.toEditableFields(),
                            errorMessage = null,
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message
                                ?: "Could not load the document.",
                        )
                    }
                },
            )
        }
    }

    fun updateField(index: Int, value: String) {
        _uiState.update { state ->
            val updated = state.editableFields.toMutableList()
            if (index !in updated.indices) return@update state
            updated[index] = updated[index].copy(value = value)
            state.copy(editableFields = updated)
        }
    }

    fun approveAndVerify() {
        val state = _uiState.value
        val document = state.document ?: return
        if (state.isSaving || state.editableFields.isEmpty()) return

        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    isSaving = true,
                    errorMessage = null,
                    successMessage = null,
                )
            }
            val edits = state.editableFields.map {
                FieldEdit(
                    fieldName = it.fieldName,
                    value = it.value,
                    confidence = 1.0,
                )
            }
            reviewDocument(
                id = document.id,
                fields = edits,
                reviewer = REVIEWER,
                reviewNotes = "Approved from the Android review screen",
            ).fold(
                onSuccess = { reviewed ->
                    val verified = reviewed.status == DocumentStatus.VERIFIED
                    val stillNeedsReview = reviewed.validation?.errors.orEmpty()
                    _uiState.update {
                        it.copy(
                            isSaving = false,
                            document = reviewed,
                            editableFields = reviewed.toEditableFields(),
                            verified = verified,
                            successMessage = if (verified) {
                                "Document approved and verified."
                            } else {
                                null
                            },
                            errorMessage = if (verified) {
                                null
                            } else {
                                "The document still requires review. " +
                                    (stillNeedsReview.joinToString(" ").takeIf { message ->
                                        message.isNotBlank()
                                    } ?: "Check the validation alerts below.")
                            },
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isSaving = false,
                            errorMessage = error.message
                                ?: "Could not submit the review. Try again.",
                        )
                    }
                },
            )
        }
    }

    /**
     * Correct (or confirm) the document type. The backend swaps in the new
     * type's schema fields and re-runs validation; values the reviewer has
     * already typed for fields that exist in both schemas are kept.
     */
    fun changeDocumentType(type: DocumentType) {
        val state = _uiState.value
        val document = state.document ?: return
        if (state.isChangingType || state.isSaving) return
        if (type == document.documentType && (document.classificationConfidence ?: 0.0) >= 1.0) return

        viewModelScope.launch {
            _uiState.update { it.copy(isChangingType = true, errorMessage = null, successMessage = null) }
            updateDocumentType(document.id, type).fold(
                onSuccess = { updated ->
                    val typedValues = state.editableFields.associate { it.fieldName to it.value }
                    val merged = updated.toEditableFields().map { field ->
                        val typed = typedValues[field.fieldName]
                        if (typed != null && typed != field.value) field.copy(value = typed) else field
                    }
                    _uiState.update {
                        it.copy(
                            isChangingType = false,
                            document = updated,
                            editableFields = merged,
                            successMessage = "Document type set to ${type.displayName}.",
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isChangingType = false,
                            errorMessage = error.message ?: "Could not change the document type.",
                        )
                    }
                },
            )
        }
    }

    fun clearMessages() {
        _uiState.update { it.copy(errorMessage = null, successMessage = null) }
    }

    private fun Document.toEditableFields(): List<EditableFieldUi> = fields.map {
        EditableFieldUi(
            fieldName = it.fieldName,
            value = it.value,
            confidence = it.confidence,
            page = it.page,
            source = it.source,
        )
    }

    private companion object {
        const val REVIEWER = "android-app"
    }
}
