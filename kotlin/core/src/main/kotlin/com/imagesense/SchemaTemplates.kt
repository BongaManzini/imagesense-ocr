package com.imagesense

import java.util.Locale
import kotlin.math.max
import kotlin.math.min

enum class MatchConfidence {
    HIGH_CONFIDENCE,
    MODERATE,
    LOW_CONFIDENCE,
    ORDINAL_FALLBACK,
    UNMAPPED
}

data class HeaderMatch(
    val targetColumn: String,
    val sourceIndex: Int?,
    val sourceHeader: String?,
    val score: Double,
    val confidence: MatchConfidence
)

data class ExportMappingConfig(
    val accountCode: String = "200",
    val customerCode: String = "CASH001",
    val sageTaxType: String = "Standard Rate (15%)",
    val xeroTaxType: String = "Tax on Purchases",
    val qboTaxCode: String = "Standard",
    val invoicePrefix: String = "INV",
    val startingNumber: Int = 1,
    val vendorDefault: String = "Standard Supplier",
    val currency: String = "ZAR"
)

data class SmmeSchema(
    val id: String,
    val name: String,
    val sector: String,
    val description: String,
    val columns: List<String>,
    val aliases: Map<String, List<String>>,
    val mathRule: String? = null
)

/**
 * SMME Schema Templates, Fuzzy Header Matcher, and Accounting CSV Exporters
 * (Kotlin port of schema_templates.py). Pure Kotlin (:core).
 */
object SchemaTemplates {

    val SCHEMAS: Map<String, SmmeSchema> = mapOf(
        "retail_invoice" to SmmeSchema(
            id = "retail_invoice",
            name = "Retail & Supplier Invoice",
            sector = "Retail, Spaza, Wholesale & Convenience",
            description = "Supplier delivery notes, cash till slips, invoices with inventory lines",
            columns = listOf("Item Code", "Description", "Quantity", "Unit Price", "VAT / Tax", "Total"),
            aliases = mapOf(
                "Item Code" to listOf("code", "sku", "item", "part", "ref", "prd", "id", "barcode"),
                "Description" to listOf("description", "desc", "details", "item name", "product", "particulars"),
                "Quantity" to listOf("qty", "quantity", "count", "units", "pcs", "volume", "qnty"),
                "Unit Price" to listOf("unit price", "price", "rate", "cost", "unit cost", "unit rate"),
                "VAT / Tax" to listOf("vat", "tax", "tax amt", "vat amt", "gst"),
                "Total" to listOf("total", "amount", "line total", "ext price", "subtotal", "amt", "inclusive")
            ),
            mathRule = "Quantity * Unit Price == Total"
        ),
        "logistics_waybill" to SmmeSchema(
            id = "logistics_waybill",
            name = "Logistics & Proof of Delivery (POD)",
            sector = "Logistics, Couriers & Transport",
            description = "Signed waybills, delivery confirmation dockets, driver logbooks",
            columns = listOf("Waybill #", "Recipient Name", "Timestamp / Date", "Destination", "Status"),
            aliases = mapOf(
                "Waybill #" to listOf("waybill", "waybill #", "tracking #", "pod #", "consignment", "docket"),
                "Recipient Name" to listOf("recipient", "receiver", "customer", "received by", "consignee", "name"),
                "Timestamp / Date" to listOf("date", "time", "timestamp", "delivery date", "received on"),
                "Destination" to listOf("destination", "address", "delivery address", "drop off", "location"),
                "Status" to listOf("status", "condition", "delivery status", "remarks", "sign")
            )
        ),
        "medical_clinic" to SmmeSchema(
            id = "medical_clinic",
            name = "Medical & Clinic Lab Results",
            sector = "Medical, Dental & Diagnostics",
            description = "Scanned pathology results, paper patient intake records, medicine lists",
            columns = listOf("Date", "Test / Marker", "Measured Value", "Unit", "Reference Range"),
            aliases = mapOf(
                "Date" to listOf("date", "test date", "collected", "reported"),
                "Test / Marker" to listOf("test", "marker", "investigation", "parameter", "analyte", "examination"),
                "Measured Value" to listOf("result", "value", "measured value", "reading", "observed"),
                "Unit" to listOf("unit", "units", "uom", "metric"),
                "Reference Range" to listOf("reference", "range", "ref range", "normal range", "interval")
            )
        ),
        "construction_timesheet" to SmmeSchema(
            id = "construction_timesheet",
            name = "Construction & Timesheet Dockets",
            sector = "Construction, Contracting & Trades",
            description = "Site timesheets, material receipt slips, hardware dockets, job costing",
            columns = listOf("Worker ID / Name", "Date", "Site / Job Name", "Hours / Qty", "Rate / Unit Cost", "Total"),
            aliases = mapOf(
                "Worker ID / Name" to listOf("worker", "employee", "name", "id", "staff", "technician", "operator"),
                "Date" to listOf("date", "day", "work date"),
                "Site / Job Name" to listOf("site", "job", "project", "location", "cost code"),
                "Hours / Qty" to listOf("hours", "hrs", "qty", "quantity", "worked", "units"),
                "Rate / Unit Cost" to listOf("rate", "hourly rate", "unit price", "cost", "unit cost"),
                "Total" to listOf("total", "amount", "cost total", "pay", "line cost")
            ),
            mathRule = "Hours / Qty * Rate / Unit Cost == Total"
        ),
        "education_register" to SmmeSchema(
            id = "education_register",
            name = "Education Attendance & Rosters",
            sector = "Education, Schools & Tutoring Centres",
            description = "Attendance registers, physical grade sheets, test score rosters",
            columns = listOf("Student ID", "Student Name", "Test 1 / Date", "Test 2 / Status", "Final Grade / Result"),
            aliases = mapOf(
                "Student ID" to listOf("student id", "id", "roll no", "adm #", "student #"),
                "Student Name" to listOf("student name", "name", "full name", "learner"),
                "Test 1 / Date" to listOf("test 1", "score 1", "session 1", "assignment 1", "attendance"),
                "Test 2 / Status" to listOf("test 2", "score 2", "session 2", "exam", "status"),
                "Final Grade / Result" to listOf("final grade", "grade", "total score", "result", "mark", "average")
            )
        ),
        "bank_statement" to SmmeSchema(
            id = "bank_statement",
            name = "Bank Statement & Cashbook",
            sector = "Finance & Bookkeeping",
            description = "Bank statements, merchant slips, cashbooks for reconciliation",
            columns = listOf("Date", "Description", "Debit", "Credit", "Balance"),
            aliases = mapOf(
                "Date" to listOf("date", "txn date", "transaction date", "value date"),
                "Description" to listOf("description", "narration", "details", "particulars", "reference"),
                "Debit" to listOf("debit", "withdrawal", "dr", "outflow", "paid out"),
                "Credit" to listOf("credit", "deposit", "cr", "inflow", "paid in"),
                "Balance" to listOf("balance", "running balance", "closing balance", "bal")
            )
        )
    )

    private val nonAlnumRegex = Regex("""[^a-z0-9\s]""")
    private val multiSpaceRegex = Regex("""\s+""")

    fun normalizeHeader(header: String): String =
        nonAlnumRegex.replace(header.lowercase(Locale.ENGLISH), " ")
            .let { multiSpaceRegex.replace(it, " ").trim() }

    fun levenshteinDistance(a: String, b: String): Int {
        if (a == b) return 0
        if (a.isEmpty()) return b.length
        if (b.isEmpty()) return a.length

        var prev = IntArray(b.length + 1) { it }
        var curr = IntArray(b.length + 1)

        for (i in a.indices) {
            curr[0] = i + 1
            for (j in b.indices) {
                val cost = if (a[i] == b[j]) 0 else 1
                curr[j + 1] = min(min(curr[j] + 1, prev[j + 1] + 1), prev[j] + cost)
            }
            val tmp = prev
            prev = curr
            curr = tmp
        }
        return prev[b.length]
    }

    fun similarity(a: String, b: String): Double {
        val na = normalizeHeader(a)
        val nb = normalizeHeader(b)
        if (na.isEmpty() && nb.isEmpty()) return 1.0
        val maxLen = max(na.length, nb.length)
        if (maxLen == 0) return 0.0
        return 1.0 - (levenshteinDistance(na, nb).toDouble() / maxLen.toDouble())
    }

    fun fuzzyMatchHeaders(
        sourceHeaders: List<String>,
        schemaId: String = "retail_invoice",
        customAliases: Map<String, List<String>> = emptyMap()
    ): List<HeaderMatch> {
        val schema = SCHEMAS[schemaId] ?: SCHEMAS.getValue("retail_invoice")
        val usedIndices = mutableSetOf<Int>()
        val results = mutableListOf<HeaderMatch>()

        for ((targetIdx, targetCol) in schema.columns.withIndex()) {
            val candidates = buildList {
                add(targetCol)
                addAll(schema.aliases[targetCol].orEmpty())
                addAll(customAliases[targetCol].orEmpty())
            }

            var bestIdx: Int? = null
            var bestScore = 0.0

            sourceHeaders.forEachIndexed { sIdx, sHeader ->
                if (sIdx in usedIndices) return@forEachIndexed
                val normSrc = normalizeHeader(sHeader)
                for (cand in candidates) {
                    val normCand = normalizeHeader(cand)
                    var score = similarity(normSrc, normCand)
                    if (normSrc.isNotEmpty() && normCand.isNotEmpty() &&
                        (normCand in normSrc || normSrc in normCand)
                    ) {
                        score = max(score, 0.78)
                    }
                    if (score > bestScore) {
                        bestScore = score
                        bestIdx = sIdx
                    }
                }
            }

            val confidence = when {
                bestScore >= 0.85 -> MatchConfidence.HIGH_CONFIDENCE
                bestScore >= 0.65 -> MatchConfidence.MODERATE
                bestScore >= 0.50 -> MatchConfidence.LOW_CONFIDENCE
                targetIdx < sourceHeaders.size && targetIdx !in usedIndices -> {
                    bestIdx = targetIdx
                    bestScore = 0.40
                    MatchConfidence.ORDINAL_FALLBACK
                }
                else -> {
                    bestIdx = null
                    bestScore = 0.0
                    MatchConfidence.UNMAPPED
                }
            }

            if (bestIdx != null) usedIndices.add(bestIdx)
            results.add(
                HeaderMatch(
                    targetColumn = targetCol,
                    sourceIndex = bestIdx,
                    sourceHeader = bestIdx?.let { sourceHeaders[it] },
                    score = bestScore,
                    confidence = confidence
                )
            )
        }
        return results
    }

    private val formulaPrefixes = setOf('=', '+', '-', '@', '\t', '\r')
    private val invisibleLeadingChars = setOf('\ufeff', '\u200b', '\u200c', '\u200d', '\u2060', '\u00a0', ' ', '\t', '\r', '\n')
    private val genuineNumberRegex = Regex("""^-?\d[\d,\s]*(\.\d+)?$""")
    private val parenNegativeRegex = Regex("""^\(\s*\d[\d,\s]*(\.\d+)?\s*\)$""")

    fun sanitizeSpreadsheetCell(value: String?): String {
        if (value == null) return ""
        val trimmed = value.trimStart { it in invisibleLeadingChars }
        if (trimmed.isEmpty()) return value
        if (genuineNumberRegex.matches(trimmed) || parenNegativeRegex.matches(trimmed)) {
            return value
        }
        return if (trimmed[0] in formulaPrefixes || value[0] in formulaPrefixes) "'$value" else value
    }

    private fun csvEscape(value: String): String {
        val safe = sanitizeSpreadsheetCell(value)
        val needsQuote = safe.contains(',') || safe.contains('"') || safe.contains('\n')
        return if (needsQuote) "\"${safe.replace("\"", "\"\"")}\"" else safe
    }

    fun toCsv(rows: List<List<String>>): String =
        rows.joinToString("\n") { row -> row.joinToString(",") { csvEscape(it) } }

    private fun formatAccountingNumber(rawVal: String?, default: String = "0.00"): String {
        val parsed = AuditEngine.parseNumberSafe(rawVal) ?: return default
        return "%.2f".format(Locale.US, parsed)
    }

    private fun formatAccountingQty(rawVal: String?, default: String = "1"): String {
        val parsed = AuditEngine.parseNumberSafe(rawVal) ?: return default
        return if (parsed % 1.0 == 0.0) parsed.toLong().toString() else parsed.toString()
    }

    fun exportSagePastelCsv(
        tableData: List<List<String>>,
        schemaId: String = "retail_invoice",
        customerCode: String? = null,
        mappingConfig: ExportMappingConfig = ExportMappingConfig()
    ): String {
        val effCustomer = customerCode ?: mappingConfig.customerCode
        val headers = listOf(
            "RecordType", "AccountCode", "Date", "Reference",
            "ItemCode", "Description", "Quantity", "UnitPrice", "TaxType", "LineTotal"
        )
        if (tableData.size < 2) return toCsv(listOf(headers))
        val matches = fuzzyMatchHeaders(tableData[0], schemaId)
        val itemIdx = matches.find { it.targetColumn == "Item Code" }?.sourceIndex
        val descIdx = matches.find { it.targetColumn == "Description" }?.sourceIndex
        val qtyIdx = matches.find { it.targetColumn == "Quantity" }?.sourceIndex
        val priceIdx = matches.find { it.targetColumn == "Unit Price" }?.sourceIndex
        val totalIdx = matches.find { it.targetColumn == "Total" }?.sourceIndex
        val dateIdx = matches.find { it.targetColumn == "Date" }?.sourceIndex

        val out = mutableListOf(headers)
        tableData.drop(1).forEachIndexed { idx, row ->
            val rNum = idx + 1
            val refNum = mappingConfig.startingNumber + idx
            val itemCode = itemIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() } ?: "ITEM%03d".format(rNum)
            val date = dateIdx?.let { row.getOrNull(it) }?.let { AuditEngine.parseDateSafe(it).isoDate ?: it }.orEmpty()
            val desc = descIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() } ?: "Line Item $rNum"
            val qty = formatAccountingQty(qtyIdx?.let { row.getOrNull(it) }, "1")
            val price = formatAccountingNumber(priceIdx?.let { row.getOrNull(it) }, "0.00")
            val total = formatAccountingNumber(totalIdx?.let { row.getOrNull(it) }, "0.00")
            out.add(listOf("LINE", effCustomer, date, "${mappingConfig.invoicePrefix}-$refNum", itemCode, desc, qty, price, mappingConfig.sageTaxType, total))
        }
        return toCsv(out)
    }

    fun exportXeroBillCsv(
        tableData: List<List<String>>,
        contactName: String? = null,
        invoiceNumber: String? = null,
        invoiceDate: String = "",
        mappingConfig: ExportMappingConfig = ExportMappingConfig()
    ): String {
        val effContact = contactName ?: mappingConfig.vendorDefault
        val effInv = invoiceNumber ?: "${mappingConfig.invoicePrefix}-OCR-%03d".format(mappingConfig.startingNumber)
        val headers = listOf(
            "*ContactName", "EmailAddress", "POAddressLine1", "*InvoiceNumber", "Reference",
            "*InvoiceDate", "*DueDate", "Total", "InventoryItemCode", "*Description",
            "*Quantity", "*UnitAmount", "Discount", "*AccountCode", "*TaxType"
        )
        if (tableData.size < 2) return toCsv(listOf(headers))
        val matches = fuzzyMatchHeaders(tableData[0], "retail_invoice")
        val itemIdx = matches.find { it.targetColumn == "Item Code" }?.sourceIndex
        val descIdx = matches.find { it.targetColumn == "Description" }?.sourceIndex
        val qtyIdx = matches.find { it.targetColumn == "Quantity" }?.sourceIndex
        val priceIdx = matches.find { it.targetColumn == "Unit Price" }?.sourceIndex
        val totalIdx = matches.find { it.targetColumn == "Total" }?.sourceIndex
        val normDate = AuditEngine.parseDateSafe(invoiceDate).isoDate ?: invoiceDate

        val out = mutableListOf(headers)
        tableData.drop(1).forEachIndexed { idx, row ->
            val rNum = idx + 1
            val itemCode = itemIdx?.let { row.getOrNull(it) }.orEmpty()
            val desc = descIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() } ?: "Item $rNum"
            val qty = formatAccountingQty(qtyIdx?.let { row.getOrNull(it) }, "1")
            val unitAmt = formatAccountingNumber(priceIdx?.let { row.getOrNull(it) }, "0.00")
            val total = totalIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() }?.let { formatAccountingNumber(it, "") }.orEmpty()
            out.add(listOf(effContact, "", "", effInv, "ImageSense-OCR", normDate, "", total, itemCode, desc, qty, unitAmt, "", mappingConfig.accountCode, mappingConfig.xeroTaxType))
        }
        return toCsv(out)
    }

    fun exportQuickBooksCsv(
        tableData: List<List<String>>,
        vendor: String? = null,
        billNo: String? = null,
        billDate: String = "",
        mappingConfig: ExportMappingConfig = ExportMappingConfig()
    ): String {
        val effVendor = vendor ?: mappingConfig.vendorDefault
        val effBill = billNo ?: "${mappingConfig.invoicePrefix}-%03d".format(mappingConfig.startingNumber)
        val headers = listOf(
            "*Vendor", "*InvoiceNo", "*InvoiceDate", "*DueDate", "*Terms",
            "*Location", "*Item", "*Description", "*Quantity", "*Rate", "*Amount", "*TaxCode"
        )
        if (tableData.size < 2) return toCsv(listOf(headers))
        val matches = fuzzyMatchHeaders(tableData[0], "retail_invoice")
        val itemIdx = matches.find { it.targetColumn == "Item Code" }?.sourceIndex
        val descIdx = matches.find { it.targetColumn == "Description" }?.sourceIndex
        val qtyIdx = matches.find { it.targetColumn == "Quantity" }?.sourceIndex
        val priceIdx = matches.find { it.targetColumn == "Unit Price" }?.sourceIndex
        val totalIdx = matches.find { it.targetColumn == "Total" }?.sourceIndex
        val normDate = AuditEngine.parseDateSafe(billDate).isoDate ?: billDate

        val out = mutableListOf(headers)
        tableData.drop(1).forEachIndexed { idx, row ->
            val rNum = idx + 1
            val itemCode = itemIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() } ?: "ITEM-$rNum"
            val desc = descIdx?.let { row.getOrNull(it) }?.takeIf { it.isNotBlank() } ?: "Service/Good $rNum"
            val qty = formatAccountingQty(qtyIdx?.let { row.getOrNull(it) }, "1")
            val rate = formatAccountingNumber(priceIdx?.let { row.getOrNull(it) }, "0.00")
            val amt = formatAccountingNumber(totalIdx?.let { row.getOrNull(it) }, "0.00")
            out.add(listOf(effVendor, effBill, normDate, "", "Net 30", "Main", itemCode, desc, qty, rate, amt, mappingConfig.qboTaxCode))
        }
        return toCsv(out)
    }
}
