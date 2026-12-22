use crate::audit::normalize_date;
use crate::models::HrRecord;
use regex::Regex;

/// Extracts structured HR onboarding / contract fields and checks for signed-copy indicators.
pub fn extract_hr_record(filename: &str, raw_text: &str) -> HrRecord {
    let name_re = Regex::new(r"(?im)^(?:employee\s*name|full\s*name|name)\s*[:\-]\s*(.+)$").unwrap();
    let id_re = Regex::new(r"(?i)(?:id\s*(?:no|number)?|sa\s*id)\s*[:\-]?\s*(\d{13}|\d[\d\s\-]{8,16})").unwrap();
    let role_re = Regex::new(r"(?im)^(?:role|position|title|contract\s*type)\s*[:\-]\s*(.+)$").unwrap();
    let date_re = Regex::new(r"(?im)^(?:effective\s*date|start\s*date|date\s*signed|date)\s*[:\-]\s*(.+)$").unwrap();

    let employee_name = name_re
        .captures(raw_text)
        .map(|c| c[1].trim().to_string())
        .unwrap_or_else(|| "Unidentified Employee".into());

    let id_number = id_re
        .captures(raw_text)
        .map(|c| c[1].replace(' ', ""))
        .unwrap_or_else(|| "Missing".into());

    let role_or_contract_type = role_re
        .captures(raw_text)
        .map(|c| c[1].trim().to_string())
        .unwrap_or_else(|| "Employment Agreement".into());

    let effective_date = date_re
        .captures(raw_text)
        .map(|c| normalize_date(&c[1]))
        .unwrap_or_else(|| "Unspecified".into());

    let lower = raw_text.to_lowercase();
    let signature_present = lower.contains("signed:")
        || lower.contains("signature: [present]")
        || lower.contains("signature verified")
        || lower.contains("/s/")
        || (lower.contains("signed") && !lower.contains("unsigned") && !lower.contains("missing signature"));

    let witness_or_hr_stamp = lower.contains("witness") || lower.contains("hr stamp") || lower.contains("company stamp");

    let mut notes = Vec::new();
    if id_number == "Missing" {
        notes.push("SA ID / Employee ID number not detected.".into());
    }
    if !signature_present {
        notes.push("Employee signature block not verified — physical sign-off required.".into());
    }
    if !witness_or_hr_stamp {
        notes.push("No HR/Witness counter-signature or company stamp detected.".into());
    }

    let status = if signature_present && id_number != "Missing" {
        "Digitized & Signed".into()
    } else if signature_present {
        "Signed (Missing ID)".into()
    } else {
        "Pending Physical Signature".into()
    };

    HrRecord {
        document_name: filename.to_string(),
        employee_name,
        id_number,
        role_or_contract_type,
        effective_date,
        signature_present,
        witness_or_hr_stamp,
        status,
        notes,
    }
}
