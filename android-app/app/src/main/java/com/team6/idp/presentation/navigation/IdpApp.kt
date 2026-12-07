package com.team6.idp.presentation.navigation

import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.automirrored.outlined.List
import androidx.compose.material.icons.filled.BarChart
import androidx.compose.material.icons.filled.CloudUpload
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.BarChart
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.team6.idp.di.AppContainer
import com.team6.idp.presentation.analytics.AnalyticsScreen
import com.team6.idp.presentation.analytics.AnalyticsViewModel
import com.team6.idp.presentation.common.SimpleViewModelFactory
import com.team6.idp.presentation.queue.QueueScreen
import com.team6.idp.presentation.queue.QueueViewModel
import com.team6.idp.presentation.review.ReviewScreen
import com.team6.idp.presentation.review.ReviewViewModel
import com.team6.idp.presentation.search.SearchScreen
import com.team6.idp.presentation.search.SearchViewModel
import com.team6.idp.presentation.settings.BackendSettingsDialog
import com.team6.idp.presentation.settings.SettingsViewModel
import com.team6.idp.presentation.upload.UploadScreen
import com.team6.idp.presentation.upload.UploadViewModel

private object Routes {
    const val UPLOAD = "upload"
    const val QUEUE = "queue"
    const val SEARCH = "search"
    const val ANALYTICS = "analytics"
    const val REVIEW = "review/{documentId}"

    fun review(documentId: String): String = "review/${Uri.encode(documentId)}"
}

private data class TabDestination(
    val route: String,
    val label: String,
    val selectedIcon: ImageVector,
    val unselectedIcon: ImageVector,
)

private val tabs = listOf(
    TabDestination(
        route = Routes.UPLOAD,
        label = "Capture",
        selectedIcon = Icons.Filled.CloudUpload,
        unselectedIcon = Icons.Outlined.CloudUpload,
    ),
    TabDestination(
        route = Routes.QUEUE,
        label = "Queue",
        selectedIcon = Icons.AutoMirrored.Filled.List,
        unselectedIcon = Icons.AutoMirrored.Outlined.List,
    ),
    TabDestination(
        route = Routes.SEARCH,
        label = "Search",
        selectedIcon = Icons.Filled.Search,
        unselectedIcon = Icons.Outlined.Search,
    ),
    TabDestination(
        route = Routes.ANALYTICS,
        label = "Analytics",
        selectedIcon = Icons.Filled.BarChart,
        unselectedIcon = Icons.Outlined.BarChart,
    ),
)

@Composable
fun IdpApp(container: AppContainer) {
    val navController = rememberNavController()
    val context = LocalContext.current
    var showSettings by rememberSaveable { mutableStateOf(false) }
    val settingsViewModel: SettingsViewModel = viewModel(
        factory = remember {
            SimpleViewModelFactory {
                SettingsViewModel(container.settingsRepository)
            }
        },
    )
    val baseUrl by settingsViewModel.baseUrl.collectAsStateWithLifecycle()

    val backStackEntry by navController.currentBackStackEntryAsState()
    val currentRoute = backStackEntry?.destination?.route
    val showBottomBar = tabs.any { it.route == currentRoute }

    fun navigateToTab(route: String) {
        navController.navigate(route) {
            popUpTo(navController.graph.findStartDestination().id) {
                saveState = true
            }
            launchSingleTop = true
            restoreState = true
        }
    }

    Scaffold(
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        bottomBar = {
            if (showBottomBar) {
                NavigationBar {
                    tabs.forEach { tab ->
                        val selected = currentRoute == tab.route
                        NavigationBarItem(
                            selected = selected,
                            onClick = { navigateToTab(tab.route) },
                            icon = {
                                Icon(
                                    imageVector = if (selected) {
                                        tab.selectedIcon
                                    } else {
                                        tab.unselectedIcon
                                    },
                                    contentDescription = tab.label,
                                )
                            },
                            label = { Text(tab.label) },
                        )
                    }
                }
            }
        },
    ) { innerPadding ->
        NavHost(
            navController = navController,
            startDestination = Routes.UPLOAD,
            modifier = Modifier.padding(innerPadding),
        ) {
            composable(Routes.UPLOAD) {
                val viewModel: UploadViewModel = viewModel(
                    factory = remember {
                        SimpleViewModelFactory {
                            UploadViewModel(
                                uploadDocuments = container.uploadDocuments,
                                contentResolver = container.contentResolver,
                            )
                        }
                    },
                )
                UploadScreen(
                    viewModel = viewModel,
                    onOpenSettings = { showSettings = true },
                    onUploadComplete = { navigateToTab(Routes.QUEUE) },
                )
            }

            composable(Routes.QUEUE) {
                val viewModel: QueueViewModel = viewModel(
                    factory = remember {
                        SimpleViewModelFactory {
                            QueueViewModel(container.getDocuments)
                        }
                    },
                )
                QueueScreen(
                    viewModel = viewModel,
                    onOpenSettings = { showSettings = true },
                    onDocumentClick = { documentId ->
                        navController.navigate(Routes.review(documentId))
                    },
                )
            }

            composable(Routes.SEARCH) {
                val viewModel: SearchViewModel = viewModel(
                    factory = remember {
                        SimpleViewModelFactory {
                            SearchViewModel(container.searchDocuments)
                        }
                    },
                )
                SearchScreen(
                    viewModel = viewModel,
                    onOpenSettings = { showSettings = true },
                    onDocumentClick = { documentId ->
                        navController.navigate(Routes.review(documentId))
                    },
                )
            }

            composable(Routes.REVIEW) { entry ->
                val documentId = entry.arguments?.getString("documentId").orEmpty()
                val viewModel: ReviewViewModel = viewModel(
                    key = documentId,
                    factory = remember(documentId) {
                        SimpleViewModelFactory {
                            ReviewViewModel(
                                documentId = documentId,
                                getDocument = container.getDocument,
                                reviewDocument = container.reviewDocument,
                                updateDocumentType = container.updateDocumentType,
                            )
                        }
                    },
                )
                ReviewScreen(
                    viewModel = viewModel,
                    onOpenSettings = { showSettings = true },
                    onBack = { navController.popBackStack() },
                    onApproved = { navController.popBackStack() },
                )
            }

            composable(Routes.ANALYTICS) {
                val viewModel: AnalyticsViewModel = viewModel(
                    factory = remember {
                        SimpleViewModelFactory {
                            AnalyticsViewModel(
                                getMetrics = container.getMetrics,
                                exportDocument = container.exportDocument,
                            )
                        }
                    },
                )
                AnalyticsScreen(
                    viewModel = viewModel,
                    onOpenSettings = { showSettings = true },
                )
            }
        }
    }

    if (showSettings) {
        BackendSettingsDialog(
            currentBaseUrl = baseUrl,
            onDismiss = { showSettings = false },
            onSave = { rawValue ->
                settingsViewModel.save(rawValue)?.also {
                    Toast.makeText(context, "Backend URL saved", Toast.LENGTH_SHORT).show()
                }
            },
            onResetToDefault = {
                settingsViewModel.resetToDefault()
                Toast.makeText(context, "Using emulator default URL", Toast.LENGTH_SHORT).show()
            },
        )
    }
}
