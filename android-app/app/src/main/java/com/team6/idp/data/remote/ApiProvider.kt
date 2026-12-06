package com.team6.idp.data.remote

import com.google.gson.Gson
import com.team6.idp.domain.repository.SettingsRepository
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory

/**
 * Rebuilds Retrofit only when the user changes the backend URL.
 *
 * The API is looked up per network call, so a new LAN IP saved in Settings takes
 * effect immediately without restarting the app.
 */
class ApiProvider(
    private val settingsRepository: SettingsRepository,
    private val client: OkHttpClient,
    private val gson: Gson,
) {
    private val lock = Any()
    private var cachedBaseUrl: String? = null
    private var cachedApi: IdpApi? = null

    fun api(): IdpApi {
        val baseUrl = settingsRepository.currentBaseUrl()
        val currentApi = cachedApi
        if (currentApi != null && cachedBaseUrl == baseUrl) return currentApi

        return synchronized(lock) {
            val api = cachedApi
            if (api != null && cachedBaseUrl == baseUrl) {
                api
            } else {
                val retrofit = Retrofit.Builder()
                    .baseUrl(baseUrl)
                    .client(client)
                    .addConverterFactory(GsonConverterFactory.create(gson))
                    .build()
                retrofit.create(IdpApi::class.java).also {
                    cachedBaseUrl = baseUrl
                    cachedApi = it
                }
            }
        }
    }
}
