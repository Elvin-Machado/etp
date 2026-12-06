package com.team6.idp.data.remote

import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.team6.idp.BuildConfig
import com.team6.idp.domain.repository.SettingsRepository
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import java.util.concurrent.TimeUnit

class NetworkModule(settingsRepository: SettingsRepository) {
    val gson: Gson = GsonBuilder().create()

    val okHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(180, TimeUnit.SECONDS)
        .writeTimeout(180, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .addInterceptor(
            HttpLoggingInterceptor().apply {
                level = if (BuildConfig.DEBUG) {
                    HttpLoggingInterceptor.Level.BASIC
                } else {
                    HttpLoggingInterceptor.Level.NONE
                }
            },
        )
        .build()

    val apiProvider: ApiProvider = ApiProvider(
        settingsRepository = settingsRepository,
        client = okHttpClient,
        gson = gson,
    )
}
