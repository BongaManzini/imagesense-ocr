package com.imagesense.android

import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.imagesense.DocumentAuditResult
import com.imagesense.PrivacyMode

/**
 * Jetpack Compose + Material 3 Review, Privacy Toggle & Capture Frame UI.
 */
@Composable
fun ImageSenseAppScreen(
    tableData: List<List<String>>,
    auditResult: DocumentAuditResult?,
    privacyMode: PrivacyMode,
    onTogglePrivacy: (PrivacyMode) -> Unit,
    onCaptureClick: () -> Unit,
    onRetakeClick: () -> Unit,
    onCellChanged: (row: Int, col: Int, value: String) -> Unit,
    onExportClick: (format: String) -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Text("ImageSense OCR Mobile", style = MaterialTheme.typography.titleLarge)

        // POPIA Privacy Mode Switch (Offline Only default)
        Card(modifier = Modifier.fillMaxWidth()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = if (privacyMode == PrivacyMode.OFFLINE_ONLY)
                            "Offline Only (On-Device POPIA Safe)"
                        else
                            "Cloud VLM Sync via Server (HTTPS)",
                        style = MaterialTheme.typography.titleSmall
                    )
                    Text(
                        text = if (privacyMode == PrivacyMode.OFFLINE_ONLY)
                            "Slips stay on your device. No data leaves this phone."
                        else
                            "Refines hard slips via authenticated ImageSense server.",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                Switch(
                    checked = privacyMode == PrivacyMode.CLOUD_VLM_VIA_SERVER,
                    onCheckedChange = { enabled ->
                        onTogglePrivacy(
                            if (enabled) PrivacyMode.CLOUD_VLM_VIA_SERVER else PrivacyMode.OFFLINE_ONLY
                        )
                    }
                )
            }
        }

        // CameraX Framing Guide & Glare/Blur Hint
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(110.dp)
                .border(2.dp, MaterialTheme.colorScheme.primary)
                .padding(12.dp),
            contentAlignment = Alignment.Center
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text("Align slip inside frame • Avoid glare & shadow", style = MaterialTheme.typography.bodyMedium)
                Spacer(modifier = Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = onCaptureClick) { Text("Capture Slip") }
                    OutlinedButton(onClick = onRetakeClick) { Text("Retake") }
                }
            }
        }

        // Editable Review Grid with Math Mismatch Highlighting
        val flaggedRows = auditResult?.flaggedCells?.map { it.row }?.toSet().orEmpty()
        LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            itemsIndexed(tableData.drop(1)) { idx, row ->
                val actualRow = idx + 1
                val isFlagged = actualRow in flaggedRows
                Card(
                    colors = CardDefaults.cardColors(
                        containerColor = if (isFlagged) Color(0x33EF4444) else MaterialTheme.colorScheme.surfaceVariant
                    ),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(8.dp)) {
                        Text(
                            text = if (isFlagged) "Row $actualRow • Math/Date Mismatch" else "Row $actualRow",
                            style = MaterialTheme.typography.labelMedium
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            row.forEachIndexed { colIdx, cell ->
                                OutlinedTextField(
                                    value = cell,
                                    onValueChange = { onCellChanged(actualRow, colIdx, it) },
                                    modifier = Modifier.weight(1f),
                                    singleLine = true
                                )
                            }
                        }
                    }
                }
            }
        }

        // Accounting Share Actions
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Button(onClick = { onExportClick("sage") }, modifier = Modifier.weight(1f)) { Text("Sage") }
            Button(onClick = { onExportClick("xero") }, modifier = Modifier.weight(1f)) { Text("Xero") }
            Button(onClick = { onExportClick("qbo") }, modifier = Modifier.weight(1f)) { Text("QBO") }
        }
    }
}
