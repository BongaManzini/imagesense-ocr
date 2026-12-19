package com.imagesense

import java.io.File

/**
 * CLI entry point for ImageSense-OCR Kotlin.
 * Usage:
 *   ./gradlew run --args="--audit invoice.csv --schema retail_invoice --export xero"
 * Or run with no arguments for a built-in demonstration.
 */
fun main(args: Array<String>) {
    var inputPath: String? = null
    var schemaId = "retail_invoice"
    var exportFormat = "sage"

    var i = 0
    while (i < args.size) {
        when (args[i]) {
            "--audit", "-i" -> if (i + 1 < args.size) inputPath = args[++i]
            "--schema", "-s" -> if (i + 1 < args.size) schemaId = args[++i]
            "--export", "-e" -> if (i + 1 < args.size) exportFormat = args[++i]
        }
        i++
    }

    val tableData: List<List<String>> = if (inputPath != null) {
        val file = File(inputPath)
        require(file.exists()) { "Input file not found: $inputPath" }
        file.readLines()
            .filter { it.isNotBlank() }
            .map { line -> line.split(",").map { it.trim().trim('"') } }
    } else {
        println("No --audit file provided; running built-in SMME invoice demo...\n")
        listOf(
            listOf("Code", "Desc", "Qty", "Unit Price", "VAT", "Total", "Date"),
            listOf("PRD-O1", "2L Cooking Oil", "4", "R45.50", "R27.30", "R182.00", "19/12/2026"),
            listOf("PRD-02", "10kg Maize Meal", "2", "R120,00", "R36.00", "R250.00", "19/12/2026")
        )
    }

    val refined = LlmValidator.refineTableWithLlm(tableData, schemaId = schemaId)
    println("Engine: ${refined.modelUsed}")
    println("Repairs applied (${refined.correctionsApplied.size}):")
    refined.correctionsApplied.forEach { println("  - $it") }

    println("\nMath Audit: passed=${refined.audit.mathStats.passed}, failed=${refined.audit.mathStats.failed}")
    refined.audit.mathChecks.forEach { check ->
        println("  Row ${check.rowIndex} [${check.status}]: ${check.expression}")
    }

    if (refined.audit.flaggedCells.isNotEmpty()) {
        println("\nFlagged Cells:")
        refined.audit.flaggedCells.forEach { flag ->
            println("  (${flag.row}, ${flag.col}) [${flag.severity}]: ${flag.reason}")
        }
    }

    println("\nExport ($exportFormat):")
    val exported = when (exportFormat.lowercase()) {
        "xero" -> SchemaTemplates.exportXeroBillCsv(refined.tableData)
        "qbo", "quickbooks" -> SchemaTemplates.exportQuickBooksCsv(refined.tableData)
        "csv" -> SchemaTemplates.toCsv(refined.tableData)
        else -> SchemaTemplates.exportSagePastelCsv(refined.tableData, schemaId = schemaId)
    }
    println(exported)
}
