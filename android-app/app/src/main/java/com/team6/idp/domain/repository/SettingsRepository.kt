package com.team6.idp.domain.repository

import kotlinx.coroutines.flow.StateFlow

interface SettingsRepository {
    val baseUrl: StateFlow<String>

    fun currentBaseUrl(): String

    fun setBaseUrl(normalizedUrl: String)

    fun resetBaseUrl()

    fun resolveServerPath(path: String?): String?
}
