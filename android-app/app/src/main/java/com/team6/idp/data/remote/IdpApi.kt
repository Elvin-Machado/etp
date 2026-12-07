package com.team6.idp.data.remote

import com.team6.idp.data.remote.dto.BatchProcessDto
import com.team6.idp.data.remote.dto.DocumentDto
import com.team6.idp.data.remote.dto.DocumentListDto
import com.team6.idp.data.remote.dto.DocumentTypeUpdateDto
import com.team6.idp.data.remote.dto.MetricsDto
import com.team6.idp.data.remote.dto.ReviewRequestDto
import com.team6.idp.data.remote.dto.SearchResponseDto
import okhttp3.MultipartBody
import okhttp3.ResponseBody
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming

/** Retrofit contract for the FastAPI IDP service. */
interface IdpApi {

    @Multipart
    @POST("documents/process")
    suspend fun processDocuments(
        @Part files: List<MultipartBody.Part>,
    ): BatchProcessDto

    @GET("documents")
    suspend fun listDocuments(
        @Query("page") page: Int,
        @Query("page_size") pageSize: Int,
        @Query("status") status: String? = null,
        @Query("document_type") documentType: String? = null,
        @Query("search") search: String? = null,
    ): DocumentListDto

    @GET("search")
    suspend fun searchDocuments(
        @Query("q") query: String,
        @Query("limit") limit: Int,
    ): SearchResponseDto

    @GET("documents/{id}")
    suspend fun getDocument(
        @Path("id") id: String,
    ): DocumentDto

    @PATCH("documents/{id}/review")
    suspend fun reviewDocument(
        @Path("id") id: String,
        @Body request: ReviewRequestDto,
    ): DocumentDto

    @PATCH("documents/{id}/type")
    suspend fun updateDocumentType(
        @Path("id") id: String,
        @Body request: DocumentTypeUpdateDto,
    ): DocumentDto

    @Streaming
    @GET("export/excel")
    suspend fun exportExcel(): ResponseBody

    @Streaming
    @GET("export/csv")
    suspend fun exportCsv(): ResponseBody

    @GET("metrics")
    suspend fun getMetrics(): MetricsDto
}
