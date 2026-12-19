package com.imagesense

import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

enum class PrivacyMode {
    OFFLINE_ONLY,
    CLOUD_VLM_VIA_SERVER
}

data class RefinementResult(
    val success: Boolean,
    val tableData: List<List<String>>,
    val correctionsApplied: List<String>,
    val modelUsed: String,
    val audit: DocumentAuditResult
)

/**
 * Hybrid Validation & Table Refinement Engine.
 * Security guarantee: NEVER embeds or accepts a client-side GEMINI_API_KEY and NEVER
 * calls Gemini directly from the mobile/client app. Cloud VLM refinement is routed
 * exclusively through the authenticated ImageSense backend (/api/llm_refine) over HTTPS.
 * Defaults to 100% offline deterministic AuditEngine.autoRepairTable.
 */
object LlmValidator {

    fun refineTableWithLlm(
        tableData: List<List<String>>,
        schemaId: String = "retail_invoice",
        rawText: String? = null,
        privacyMode: PrivacyMode = PrivacyMode.OFFLINE_ONLY,
        backendBaseUrl: String? = null,
        tokenStore: SecureTokenStore? = null,
        timeoutSeconds: Long = 15,
        httpPoster: ((String, String, String?, Long) -> String)? = null
    ): RefinementResult {
        if (tableData.isEmpty()) {
            val emptyAudit = AuditEngine.auditDocumentTable(tableData, schemaId)
            return RefinementResult(false, tableData, emptyList(), "none", emptyAudit)
        }

        val cleanBase = backendBaseUrl?.trim()?.trimEnd('/')
        val authToken = tokenStore?.getToken()?.trim()

        if (privacyMode == PrivacyMode.CLOUD_VLM_VIA_SERVER && !cleanBase.isNullOrEmpty()) {
            // Enforce HTTPS in production (allow http://127.0.0.1 or http://localhost only for local dev)
            val isHttps = cleanBase.startsWith("https://", ignoreCase = true)
            val isLocalDev = cleanBase.startsWith("http://127.0.0.1") || cleanBase.startsWith("http://localhost")
            if (isHttps || isLocalDev) {
                try {
                    val endpoint = "$cleanBase/api/llm_refine"
                    val payload = buildBackendPayload(tableData, schemaId, rawText)
                    val responseBody = httpPoster?.invoke(endpoint, payload, authToken, timeoutSeconds)
                        ?: postJsonToBackend(endpoint, payload, authToken, timeoutSeconds)

                    val refined = parseSimpleTableJson(responseBody)
                    if (isValidLlmTable(refined, tableData)) {
                        val nonNullRefined = refined!!
                        val audit = AuditEngine.auditDocumentTable(nonNullRefined, schemaId)
                        return RefinementResult(
                            success = true,
                            tableData = nonNullRefined,
                            correctionsApplied = listOf("Server-proxied VLM refinement applied"),
                            modelUsed = "ImageSense Backend Proxy (/api/llm_refine)",
                            audit = audit
                        )
                    }
                } catch (e: Exception) {
                    System.err.println("[LlmValidator] Backend proxy failed (${e.javaClass.simpleName}). Falling back to offline engine.")
                }
            }
        }

        val (repaired, changelog) = AuditEngine.autoRepairTable(tableData)
        val finalAudit = AuditEngine.auditDocumentTable(repaired, schemaId)
        return RefinementResult(
            success = true,
            tableData = repaired,
            correctionsApplied = changelog,
            modelUsed = "ImageSense Kotlin Local Heuristic Engine (Deterministic / Offline)",
            audit = finalAudit
        )
    }

    internal fun buildBackendPayload(
        tableData: List<List<String>>,
        schemaId: String,
        rawText: String?
    ): String {
        val tableJson = tableData.joinToString(prefix = "[", postfix = "]") { row ->
            row.joinToString(prefix = "[", postfix = "]") { cell ->
                "\"${jsonEscape(cell)}\""
            }
        }
        val safeRaw = sanitizeUntrustedMarkers(rawText?.take(800) ?: "")
        return """{"table_data":$tableJson,"schema_id":"${jsonEscape(schemaId)}","raw_text":"${jsonEscape(safeRaw)}"}"""
    }

    private fun postJsonToBackend(
        endpoint: String,
        payload: String,
        authToken: String?,
        timeoutSeconds: Long
    ): String {
        val client = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(timeoutSeconds))
            .build()

        val builder = HttpRequest.newBuilder()
            .uri(URI.create(endpoint))
            .timeout(Duration.ofSeconds(timeoutSeconds))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(payload))

        if (!authToken.isNullOrBlank()) {
            builder.header("Authorization", "Bearer $authToken")
        }

        val response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString())
        if (response.statusCode() !in 200..299) {
            throw RuntimeException("Backend HTTP ${response.statusCode()}")
        }
        return response.body()
    }

    internal fun sanitizeUntrustedMarkers(text: String): String =
        text.replace(Regex("""<<<\s*UNTRUSTED_[^>]*>>>""", RegexOption.IGNORE_CASE), "[REDACTED_MARKER]")

    internal fun isValidLlmTable(refined: List<List<String>>?, original: List<List<String>>): Boolean {
        if (refined.isNullOrEmpty()) return false
        val maxAllowedRows = maxOf(original.size * 2, original.size + 20)
        if (refined.size > maxAllowedRows) return false
        if (original.size > 2) {
            val minAllowedRows = maxOf(2, (original.size + 1) / 2)
            if (refined.size < minAllowedRows) return false
        }
        return true
    }

    private fun jsonEscape(s: String): String =
        s.replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")

    internal fun parseSimpleTableJson(body: String): List<List<String>>? {
        val marker = "\"table_data\""
        val idx = body.indexOf(marker)
        if (idx == -1) return null
        val start = body.indexOf('[', idx)
        if (start == -1) return null

        var depth = 0
        var end = -1
        for (i in start until body.length) {
            when (body[i]) {
                '[' -> depth++
                ']' -> {
                    depth--
                    if (depth == 0) {
                        end = i
                        break
                    }
                }
            }
        }
        if (end == -1) return null

        val arraySlice = body.substring(start + 1, end).trim()
        if (arraySlice.isEmpty()) return emptyList()

        val rowRegex = Regex("""\[(.*?)\]""", RegexOption.DOT_MATCHES_ALL)
        val cellRegex = Regex(""""((?:\\.|[^"\\])*)"""")
        return rowRegex.findAll(arraySlice).map { rowMatch ->
            cellRegex.findAll(rowMatch.groupValues[1]).map { cellMatch ->
                cellMatch.groupValues[1].replace("\\\"", "\"").replace("\\\\", "\\")
            }.toList()
        }.toList()
    }
}
