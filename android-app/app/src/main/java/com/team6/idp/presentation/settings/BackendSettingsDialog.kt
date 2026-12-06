package com.team6.idp.presentation.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import com.team6.idp.domain.model.BaseUrl

@Composable
fun BackendSettingsDialog(
    currentBaseUrl: String,
    onDismiss: () -> Unit,
    onSave: (String) -> String?,
    onResetToDefault: () -> Unit,
) {
    var draft by remember(currentBaseUrl) { mutableStateOf(currentBaseUrl) }
    var error by remember { mutableStateOf<String?>(null) }

    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(Icons.Outlined.Settings, contentDescription = null) },
        title = { Text("Backend connection") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "Emulator default: ${BaseUrl.DEFAULT}",
                    style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace,
                )
                Text(
                    text = "For a live phone demo, run uvicorn with --host 0.0.0.0 and enter " +
                        "your laptop's LAN address, for example " +
                        "http://192.168.1.25:8000/api/v1/. The phone and laptop must be on " +
                        "the same Wi-Fi network.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                OutlinedTextField(
                    value = draft,
                    onValueChange = {
                        draft = it
                        error = null
                    },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("API base URL") },
                    placeholder = { Text(BaseUrl.DEFAULT) },
                    singleLine = true,
                    isError = error != null,
                    supportingText = {
                        Text(
                            error ?: "Must include http:// or https:// and end with /api/v1/",
                        )
                    },
                )
                TextButton(
                    onClick = {
                        onResetToDefault()
                        draft = BaseUrl.DEFAULT
                        error = null
                    },
                ) {
                    Icon(Icons.Outlined.Wifi, contentDescription = null)
                    Text("Use emulator default", modifier = Modifier.padding(start = 8.dp))
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = {
                    if (onSave(draft) == null) {
                        error = "Enter a valid http(s) URL, for example ${BaseUrl.DEFAULT}"
                    } else {
                        onDismiss()
                    }
                },
            ) {
                Text("Save")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("Cancel")
            }
        },
    )
}
