package com.team6.idp.di

import android.content.ContentResolver
import android.content.Context
import com.team6.idp.data.download.FileDownloader
import com.team6.idp.data.remote.ApiErrorParser
import com.team6.idp.data.remote.NetworkModule
import com.team6.idp.data.repository.DocumentRepositoryImpl
import com.team6.idp.data.settings.SettingsStore
import com.team6.idp.domain.repository.DocumentRepository
import com.team6.idp.domain.repository.SettingsRepository
import com.team6.idp.domain.usecase.ExportDocumentUseCase
import com.team6.idp.domain.usecase.GetDocumentUseCase
import com.team6.idp.domain.usecase.GetDocumentsUseCase
import com.team6.idp.domain.usecase.GetMetricsUseCase
import com.team6.idp.domain.usecase.ReviewDocumentUseCase
import com.team6.idp.domain.usecase.SearchDocumentsUseCase
import com.team6.idp.domain.usecase.UpdateDocumentTypeUseCase
import com.team6.idp.domain.usecase.UploadDocumentsUseCase

/**
 * Manual dependency container for a small app. It keeps construction out of
 * composables while remaining free of annotation-processing overhead.
 */
class AppContainer(context: Context) {
    private val appContext = context.applicationContext

    val settingsRepository: SettingsRepository = SettingsStore(appContext)
    private val networkModule = NetworkModule(settingsRepository)
    private val errorParser = ApiErrorParser(networkModule.gson)
    private val fileDownloader = FileDownloader(
        client = networkModule.okHttpClient,
        settingsRepository = settingsRepository,
        context = appContext,
        errorParser = errorParser,
    )

    val documentRepository: DocumentRepository = DocumentRepositoryImpl(
        apiProvider = networkModule.apiProvider,
        settingsRepository = settingsRepository,
        fileDownloader = fileDownloader,
        contentResolver = appContext.contentResolver,
        errorParser = errorParser,
    )

    val contentResolver: ContentResolver = appContext.contentResolver

    val uploadDocuments: UploadDocumentsUseCase = UploadDocumentsUseCase(documentRepository)
    val getDocuments: GetDocumentsUseCase = GetDocumentsUseCase(documentRepository)
    val getDocument: GetDocumentUseCase = GetDocumentUseCase(documentRepository)
    val reviewDocument: ReviewDocumentUseCase = ReviewDocumentUseCase(documentRepository)
    val updateDocumentType: UpdateDocumentTypeUseCase =
        UpdateDocumentTypeUseCase(documentRepository)
    val searchDocuments: SearchDocumentsUseCase = SearchDocumentsUseCase(documentRepository)
    val getMetrics: GetMetricsUseCase = GetMetricsUseCase(documentRepository)
    val exportDocument: ExportDocumentUseCase = ExportDocumentUseCase(documentRepository)
}
