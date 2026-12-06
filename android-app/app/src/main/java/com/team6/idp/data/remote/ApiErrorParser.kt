package com.team6.idp.data.remote

import com.google.gson.Gson
import com.google.gson.JsonParser

/** Extracts FastAPI's `detail` field from an error response. */
class ApiErrorParser(private val gson: Gson) {

    fun parse(rawBody: String?): String? {
        val body = rawBody?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val detail = runCatching {
            val root = JsonParser.parseString(body)
            if (root.isJsonObject) root.asJsonObject.get("detail") else null
        }.getOrNull()

        val message = when {
            detail == null -> body
            detail.isJsonPrimitive -> detail.asString
            else -> gson.toJson(detail)
        }.trim()

        return message.takeIf { it.isNotEmpty() }?.take(MAX_MESSAGE_LENGTH)
    }

    private companion object {
        const val MAX_MESSAGE_LENGTH = 600
    }
}
