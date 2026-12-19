package com.imagesense

import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.format.ResolverStyle
import java.util.Locale
import kotlin.math.abs
import kotlin.math.round

enum class DecimalLocale { AUTO, DOT, COMMA }
enum class DateOrder { DMY, MDY }

data class DateParseResult(val isoDate: String?, val isValid: Boolean)

data class MathCheck(
    val rowIndex: Int,
    val qtyCol: Int,
    val priceCol: Int,
    val totalCol: Int,
    val qty: Double,
    val price: Double,
    val reportedTotal: Double,
    val expectedTotal: Double,
    val difference: Double,
    val passed: Boolean,
    val status: String,
    val expression: String
)

data class MathStats(
    val totalRows: Int,
    val passed: Int,
    val failed: Int,
    val skipped: Int
)

data class MathAuditResult(
    val checks: List<MathCheck>,
    val stats: MathStats
)

data class FlaggedCell(
    val row: Int,
    val col: Int,
    val reason: String,
    val severity: String
)

data class DocumentAuditResult(
    val schemaId: String,
    val mathChecks: List<MathCheck>,
    val mathStats: MathStats,
    val flaggedCells: List<FlaggedCell>,
    val passedAll: Boolean
)

/**
 * Audit & Arithmetic Validation Engine (Kotlin port of audit_engine.py).
 * Handles OCR character confusion repair, locale-aware numeric parsing,
 * date standardization, and line-item arithmetic verification.
 */
object AuditEngine {

    private val currencyEdgeRegex = Regex("""^[R$€£¥₹\s]+|[R$€£¥₹\s]+$""")
    private val digitOrCurrencyRegex = Regex("""[\d$€£R]""")
    private val datePrefixRegex = Regex("""^(date|dated|invoice date|delivery date)[:\s]+""", RegexOption.IGNORE_CASE)
    private val dateLikeRegex = Regex("""\b\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\b""")
    private val numericRegex = Regex("""^-?\d+(\.\d+)?$""")

    /**
     * Repairs common OCR character confusions in numeric and SKU fields:
     * 'O'/'o' -> '0', 'l'/'I'/'|' -> '1', '.S' -> '.5'.
     */
    fun repairNumericOcrConfusions(text: String?): String {
        if (text.isNullOrBlank()) return ""
        var t = text.trim()

        if (digitOrCurrencyRegex.containsMatchIn(t)) {
            t = t.replace(Regex("""(\d)[oO]"""), "$1" + "0")
            t = t.replace(Regex("""[oO](\d)"""), "0$1")
            t = t.replace(Regex("""\.[oO]{2}"""), ".00")
            t = t.replace(Regex("""\.[oO]"""), ".0")
            t = t.replace(Regex("""^[oO]\."""), "0.")

            t = t.replace(Regex("""(\d)[lI|](\d)"""), "$1" + "1$2")
            t = t.replace(Regex("""(\d)\.[lI|](\d)"""), "$1.1$2")
            t = t.replace(Regex("""^[lI|]\.(\d+)"""), "1.$1")

            t = t.replace(Regex("""\.[sS](\d)"""), ".5$1")
            t = t.replace(Regex("""(\d)\.[sS]{2}"""), "$1.55")

            t = t.replace(Regex("""([A-Za-z]+[-_])[oO](\d+)"""), "$1" + "0$2")
            t = t.replace(Regex("""([A-Za-z]+[-_]\d+)[oO]"""), "$1" + "0")
        }
        return t
    }

    private fun normalizeNumericSeparators(raw: String, decimalLocale: DecimalLocale): String {
        val s = raw.replace(" ", "")
        return when (decimalLocale) {
            DecimalLocale.COMMA -> s.replace(".", "").replace(",", ".")
            DecimalLocale.DOT -> s.replace(",", "")
            DecimalLocale.AUTO -> {
                val hasComma = ',' in s
                val hasDot = '.' in s
                when {
                    hasComma && hasDot -> {
                        if (s.lastIndexOf(',') > s.lastIndexOf('.')) {
                            s.replace(".", "").replace(",", ".")
                        } else {
                            s.replace(",", "")
                        }
                    }
                    hasComma -> {
                        if (Regex(""",\d{1,2}$""").containsMatchIn(s) && s.count { it == ',' } == 1) {
                            s.replace(",", ".")
                        } else {
                            s.replace(",", "")
                        }
                    }
                    else -> s
                }
            }
        }
    }

    fun parseNumberSafe(value: Any?, decimalLocale: DecimalLocale = DecimalLocale.AUTO): Double? {
        if (value == null) return null
        if (value is Number) return value.toDouble()

        var s = repairNumericOcrConfusions(value.toString())
        if (s.isEmpty()) return null

        var isNegative = false
        if (s.startsWith("(") && s.endsWith(")")) {
            isNegative = true
            s = s.substring(1, s.length - 1).trim()
        } else if (s.startsWith("-")) {
            isNegative = true
            s = s.substring(1).trim()
        }

        s = currencyEdgeRegex.replace(s, "").trim()
        s = normalizeNumericSeparators(s, decimalLocale)

        if (!numericRegex.matches(s)) return null
        val parsed = s.toDoubleOrNull() ?: return null
        return if (isNegative) -parsed else parsed
    }

    fun parseDateSafe(value: String?, dateOrder: DateOrder = DateOrder.DMY): DateParseResult {
        if (value.isNullOrBlank()) return DateParseResult(null, false)
        val cleaned = datePrefixRegex.replace(value.trim(), "").trim()

        val slashPatterns = if (dateOrder == DateOrder.MDY) {
            listOf("M/d/uuuu", "d/M/uuuu", "M-d-uuuu", "d-M-uuuu")
        } else {
            listOf("d/M/uuuu", "M/d/uuuu", "d-M-uuuu", "M-d-uuuu")
        }

        val patterns = listOf("uuuu-MM-dd") + slashPatterns + listOf(
            "uuuu/MM/dd",
            "d MMMM uuuu", "d MMM uuuu", "MMMM d, uuuu", "MMM d, uuuu",
            "d-MMM-uuuu", "d-MMMM-uuuu", "uuuu.M.d", "d.M.uuuu"
        )

        for (pattern in patterns) {
            try {
                val formatter = DateTimeFormatter.ofPattern(pattern, Locale.ENGLISH)
                    .withResolverStyle(ResolverStyle.STRICT)
                val date = LocalDate.parse(cleaned, formatter)
                return DateParseResult(date.format(DateTimeFormatter.ISO_LOCAL_DATE), true)
            } catch (_: DateTimeParseException) {
                // Try next pattern
            }
        }

        return if (dateLikeRegex.containsMatchIn(cleaned)) {
            DateParseResult(cleaned, false)
        } else {
            DateParseResult(null, false)
        }
    }

    private fun findColumnIndex(headers: List<String>, keywords: List<String>): Int? {
        headers.forEachIndexed { idx, h ->
            val lower = h.lowercase(Locale.ENGLISH)
            if (keywords.any { kw -> kw == lower || kw in lower }) return idx
        }
        return null
    }

    private fun round2(value: Double): Double = round(value * 100.0) / 100.0

    fun verifyMathEquations(
        tableData: List<List<String>>,
        qtyColIdx: Int? = null,
        priceColIdx: Int? = null,
        totalColIdx: Int? = null,
        decimalLocale: DecimalLocale = DecimalLocale.AUTO
    ): MathAuditResult {
        if (tableData.size < 2) {
            return MathAuditResult(emptyList(), MathStats(0, 0, 0, 0))
        }

        val headers = tableData[0].map { it.trim().lowercase(Locale.ENGLISH) }
        var qtyCol = qtyColIdx ?: findColumnIndex(headers, listOf("qty", "quantity", "hours", "units", "count", "pcs"))
        var priceCol = priceColIdx ?: findColumnIndex(headers, listOf("unit price", "price", "rate", "cost", "unit cost"))
        var totalCol = totalColIdx ?: findColumnIndex(headers, listOf("total", "line total", "amount", "ext price", "subtotal"))

        if (qtyCol == null || priceCol == null || totalCol == null) {
            outer@ for (row in tableData.drop(1)) {
                val nums = row.mapIndexedNotNull { i, cell ->
                    parseNumberSafe(cell, decimalLocale)?.let { i to it }
                }
                if (nums.size >= 3) {
                    for (i in nums.indices) {
                        for (j in nums.indices) {
                            if (i == j) continue
                            for (k in nums.indices) {
                                if (k == i || k == j) continue
                                val (ci, a) = nums[i]
                                val (cj, b) = nums[j]
                                val (ck, c) = nums[k]
                                if (abs((a * b) - c) <= 0.05 && c > 0.0) {
                                    qtyCol = ci
                                    priceCol = cj
                                    totalCol = ck
                                    break@outer
                                }
                            }
                        }
                    }
                }
            }
        }

        if (qtyCol == null || priceCol == null || totalCol == null) {
            return MathAuditResult(emptyList(), MathStats(0, 0, 0, 0))
        }

        val checks = mutableListOf<MathCheck>()
        var totalRows = 0
        var passedCount = 0
        var failedCount = 0
        var skippedCount = 0

        for (rIdx in 1 until tableData.size) {
            val row = tableData[rIdx]
            if (row.size <= maxOf(qtyCol, priceCol, totalCol)) continue

            val qty = parseNumberSafe(row[qtyCol], decimalLocale)
            val price = parseNumberSafe(row[priceCol], decimalLocale)
            val total = parseNumberSafe(row[totalCol], decimalLocale)

            if (qty == null || price == null || total == null) {
                skippedCount++
                continue
            }

            totalRows++
            val expected = round2(qty * price)
            val diff = round2(abs(expected - total))
            val passed = diff <= 0.05

            if (passed) passedCount++ else failedCount++
            val status = if (passed) "PASS" else "MISMATCH"
            val qtyStr = if (qty % 1.0 == 0.0) qty.toLong().toString() else qty.toString()

            checks.add(
                MathCheck(
                    rowIndex = rIdx,
                    qtyCol = qtyCol,
                    priceCol = priceCol,
                    totalCol = totalCol,
                    qty = qty,
                    price = price,
                    reportedTotal = total,
                    expectedTotal = expected,
                    difference = diff,
                    passed = passed,
                    status = status,
                    expression = "$qtyStr × %.2f = %.2f (reported: %.2f)".format(Locale.US, price, expected, total)
                )
            )
        }

        return MathAuditResult(checks, MathStats(totalRows, passedCount, failedCount, skippedCount))
    }

    fun auditDocumentTable(
        tableData: List<List<String>>,
        schemaId: String = "retail_invoice",
        decimalLocale: DecimalLocale = DecimalLocale.AUTO,
        dateOrder: DateOrder = DateOrder.DMY
    ): DocumentAuditResult {
        val mathResult = verifyMathEquations(tableData, decimalLocale = decimalLocale)
        val flagged = mutableListOf<FlaggedCell>()

        for (check in mathResult.checks) {
            if (!check.passed) {
                flagged.add(
                    FlaggedCell(
                        row = check.rowIndex,
                        col = check.totalCol,
                        reason = "Math mismatch: ${check.expression}",
                        severity = "error"
                    )
                )
            }
        }

        if (tableData.isNotEmpty()) {
            val headers = tableData[0]
            val dateCols = headers.mapIndexedNotNull { idx, h ->
                if ("date" in h.lowercase(Locale.ENGLISH)) idx else null
            }
            for (rIdx in 1 until tableData.size) {
                val row = tableData[rIdx]
                for (dCol in dateCols) {
                    if (dCol < row.size && row[dCol].isNotBlank()) {
                        val parsed = parseDateSafe(row[dCol], dateOrder)
                        if (!parsed.isValid) {
                            flagged.add(
                                FlaggedCell(
                                    row = rIdx,
                                    col = dCol,
                                    reason = "Invalid or unparsed date '${row[dCol]}'",
                                    severity = "warning"
                                )
                            )
                        }
                    }
                }
            }
        }

        val passedAll = mathResult.stats.failed == 0 && flagged.none { it.severity == "error" }
        return DocumentAuditResult(schemaId, mathResult.checks, mathResult.stats, flagged, passedAll)
    }

    fun autoRepairTable(
        tableData: List<List<String>>,
        dateOrder: DateOrder = DateOrder.DMY
    ): Pair<List<List<String>>, List<String>> {
        if (tableData.isEmpty()) return tableData to emptyList()

        val changelog = mutableListOf<String>()
        val headers = tableData[0]
        val dateCols = headers.mapIndexedNotNull { idx, h ->
            if ("date" in h.lowercase(Locale.ENGLISH)) idx else null
        }.toSet()

        val repaired = tableData.mapIndexed { rIdx, row ->
            if (rIdx == 0) {
                row
            } else {
                row.mapIndexed { cIdx, cell ->
                    var updated = repairNumericOcrConfusions(cell)
                    if (updated != cell) {
                        changelog.add("Row $rIdx Col $cIdx: OCR numeric repair '$cell' -> '$updated'")
                    }
                    if (cIdx in dateCols && updated.isNotBlank()) {
                        val dateRes = parseDateSafe(updated, dateOrder)
                        if (dateRes.isValid && dateRes.isoDate != null && dateRes.isoDate != updated) {
                            changelog.add("Row $rIdx Col $cIdx: Date standardized '$updated' -> '${dateRes.isoDate}'")
                            updated = dateRes.isoDate
                        }
                    }
                    updated
                }
            }
        }
        return repaired to changelog
    }

    data class CellProvenance(
        val row: Int,
        val col: Int,
        val value: String,
        val source: String,
        val updatedAt: String,
        val actor: String
    )

    fun buildCellProvenance(
        tableData: List<List<String>>,
        source: String = "ocr_raw",
        actor: String = "system"
    ): List<CellProvenance> {
        val ts = java.time.Instant.now().toString()
        val list = mutableListOf<CellProvenance>()
        tableData.forEachIndexed { rIdx, row ->
            row.forEachIndexed { cIdx, cell ->
                list.add(CellProvenance(rIdx, cIdx, cell, source, ts, actor))
            }
        }
        return list
    }

    fun mergeCellProvenance(
        previous: List<CellProvenance>?,
        newTable: List<List<String>>,
        source: String,
        actor: String = "system"
    ): List<CellProvenance> {
        if (previous.isNullOrEmpty()) return buildCellProvenance(newTable, source, actor)
        val ts = java.time.Instant.now().toString()
        val prevMap = previous.associateBy { it.row to it.col }
        val merged = mutableListOf<CellProvenance>()
        newTable.forEachIndexed { rIdx, row ->
            row.forEachIndexed { cIdx, cell ->
                val old = prevMap[rIdx to cIdx]
                if (old != null && old.value == cell) {
                    merged.add(old)
                } else {
                    merged.add(CellProvenance(rIdx, cIdx, cell, source, ts, actor))
                }
            }
        }
        return merged
    }
}
