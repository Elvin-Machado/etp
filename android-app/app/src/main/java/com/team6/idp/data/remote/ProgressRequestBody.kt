package com.team6.idp.data.remote

import okhttp3.MediaType
import okhttp3.RequestBody
import okio.BufferedSink
import java.io.InputStream

/**
 * Streams one multipart file while reporting bytes written to OkHttp's sink.
 *
 * The stream opener is invoked lazily so camera files and SAF content URIs are
 * not loaded into memory as a single byte array.
 */
class ProgressRequestBody(
    private val contentType: MediaType?,
    private val sizeBytes: Long,
    private val openStream: () -> InputStream,
    private val onBytesWritten: (Long) -> Unit,
) : RequestBody() {

    override fun contentType(): MediaType? = contentType

    override fun contentLength(): Long = if (sizeBytes > 0L) sizeBytes else -1L

    override fun writeTo(sink: BufferedSink) {
        openStream().use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val read = input.read(buffer)
                if (read == -1) break
                sink.write(buffer, 0, read)
                runCatching { onBytesWritten(read.toLong()) }
            }
        }
    }
}
