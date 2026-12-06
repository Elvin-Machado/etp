package com.team6.idp.domain.model

import java.net.URI
import java.net.URISyntaxException

/**
 * Base-URL rules shared by the settings dialog, Retrofit provider and image
 * resolver.
 *
 * The emulator default is `10.0.2.2`; on a physical phone the user replaces it
 * with their laptop's LAN address (for example `192.168.1.25`).
 */
object BaseUrl {
    const val DEFAULT = "http://10.0.2.2:8000/api/v1/"
    private const val DEFAULT_API_PATH = "/api/v1"

    /** Returns a canonical URL with a trailing slash, or null when invalid. */
    fun normalize(raw: String): String? {
        val trimmed = raw.trim()
        if (trimmed.isEmpty() || trimmed.any(Char::isWhitespace)) return null

        val withScheme = when {
            trimmed.startsWith("http://", ignoreCase = true) -> trimmed
            trimmed.startsWith("https://", ignoreCase = true) -> trimmed
            else -> "http://$trimmed"
        }

        val uri = try {
            URI(withScheme)
        } catch (_: URISyntaxException) {
            return null
        }

        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        val authority = uri.rawAuthority ?: return null
        if (uri.host.isNullOrBlank()) return null
        if (uri.rawQuery != null || uri.rawFragment != null) return null

        val rawPath = uri.rawPath.orEmpty()
        val path = when {
            rawPath.isBlank() || rawPath == "/" -> "$DEFAULT_API_PATH/"
            else -> rawPath.trimEnd('/') + "/"
        }
        return "$scheme://$authority$path"
    }

    /**
     * Resolve an API-relative asset (for example `/files/<id>/...png`) against
     * the server origin rather than the `/api/v1/` prefix.
     */
    fun resolveServerPath(baseUrl: String, path: String?): String? {
        if (path.isNullOrBlank()) return null
        if (path.startsWith("http://", ignoreCase = true) ||
            path.startsWith("https://", ignoreCase = true)
        ) {
            return path
        }
        val uri = try {
            URI(baseUrl)
        } catch (_: URISyntaxException) {
            return null
        }
        val scheme = uri.scheme ?: return null
        val authority = uri.rawAuthority ?: return null
        return "$scheme://$authority/${path.trimStart('/')}"
    }
}
