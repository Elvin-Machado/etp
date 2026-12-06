package com.team6.idp.data.settings

import android.content.Context
import com.team6.idp.domain.model.BaseUrl
import com.team6.idp.domain.repository.SettingsRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

class SettingsStore(context: Context) : SettingsRepository {
    private val preferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private val initialBaseUrl: String = BaseUrl.normalize(
        preferences.getString(KEY_BASE_URL, null).orEmpty(),
    ) ?: BaseUrl.DEFAULT

    private val _baseUrl = MutableStateFlow(initialBaseUrl)

    override val baseUrl: StateFlow<String> = _baseUrl.asStateFlow()

    override fun currentBaseUrl(): String = _baseUrl.value

    override fun setBaseUrl(normalizedUrl: String) {
        val safeUrl = BaseUrl.normalize(normalizedUrl) ?: BaseUrl.DEFAULT
        preferences.edit().putString(KEY_BASE_URL, safeUrl).apply()
        _baseUrl.value = safeUrl
    }

    override fun resetBaseUrl() {
        preferences.edit().remove(KEY_BASE_URL).apply()
        _baseUrl.value = BaseUrl.DEFAULT
    }

    override fun resolveServerPath(path: String?): String? =
        BaseUrl.resolveServerPath(currentBaseUrl(), path)

    private companion object {
        const val PREFS_NAME = "idp_settings"
        const val KEY_BASE_URL = "base_url"
    }
}
