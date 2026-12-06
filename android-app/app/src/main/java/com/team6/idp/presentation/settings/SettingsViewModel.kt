package com.team6.idp.presentation.settings

import androidx.lifecycle.ViewModel
import com.team6.idp.domain.model.BaseUrl
import com.team6.idp.domain.repository.SettingsRepository
import kotlinx.coroutines.flow.StateFlow

class SettingsViewModel(
    private val settingsRepository: SettingsRepository,
) : ViewModel() {

    val baseUrl: StateFlow<String> = settingsRepository.baseUrl

    /** Returns the normalized URL, or null when the input is invalid. */
    fun save(rawValue: String): String? {
        val normalized = BaseUrl.normalize(rawValue) ?: return null
        settingsRepository.setBaseUrl(normalized)
        return normalized
    }

    fun resetToDefault() {
        settingsRepository.resetBaseUrl()
    }
}
