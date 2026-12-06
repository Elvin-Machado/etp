package com.team6.idp

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import com.team6.idp.presentation.navigation.IdpApp
import com.team6.idp.ui.theme.IdpTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val container = (application as IdpApplication).container
        setContent {
            IdpTheme {
                IdpApp(container)
            }
        }
    }
}
