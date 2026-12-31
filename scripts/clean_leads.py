import pandas as pd
import sys
from pathlib import Path

# Tech keywords worth surfacing as buying signals for B2B agencies
SIGNAL_TECHS = [
    "hubspot", "salesforce", "pipedrive", "zoho", "marketo",
    "google ads", "linkedin ads", "facebook pixel", "adroll",
    "youtube ads", "klaviyo", "intercom", "calendly", "stripe",
    "shopify", "webflow", "wordpress", "leadfeeder", "apollo.io",
    "sendgrid", "mailchimp", "zendesk", "brevo", "callrail"
]

KEEP_COLS = {
    "First Name": "First Name",
    "Last Name": "Last Name",
    "Title": "Title",
    "Company Name": "Company Name",
    "Email": "Email",
    "Email Status": "Email Status",
    "Primary Email Catch-all Status": "Catch-all Status",
    "# Employees": "Employees",
    "Industry": "Industry",
    "Company Country": "Country",
    "Website": "Website",
    "Person Linkedin Url": "LinkedIn URL",
}

def format_money(val):
    try:
        num = float(val)
        if num >= 1_000_000:
            return f"${num/1_000_000:.1f}M"
        if num >= 1_000:
            return f"${num/1_000:.0f}K"
        return f"${num:,.0f}"
    except (ValueError, TypeError):
        return None

def build_buying_signal(row):
    signals = []

    # 1. Funding
    funding_amt = format_money(row.get("Latest Funding Amount"))
    funding_type = row.get("Latest Funding")
    raised_at = str(row.get("Last Raised At", ""))[:7]  # YYYY-MM
    if funding_amt and pd.notna(funding_type):
        date_str = f" ({raised_at})" if len(raised_at) == 7 else ""
        signals.append(f"Raised {funding_amt} {funding_type}{date_str}")

    # 2. Revenue (only add if no funding signal or both are useful)
    rev = format_money(row.get("Annual Revenue"))
    if rev:
        signals.append(f"{rev} est. rev")

    # 3. High-intent tech stack
    tech_raw = str(row.get("Technologies", "")).lower()
    if tech_raw and tech_raw != "nan":
        matched = []
        for t in SIGNAL_TECHS:
            if t in tech_raw and t not in matched:
                matched.append(t.title())
        if matched:
            signals.append("Tech: " + ", ".join(matched[:4]))

    return " | ".join(signals) if signals else ""

def clean_apollo_csv(input_path, output_path=None, verified_only=True, one_per_company=True):
    df = pd.read_csv(input_path)
    original_count = len(df)

    # Filter to Verified emails only
    if verified_only and "Email Status" in df.columns:
        df = df[df["Email Status"].astype(str).str.strip().str.lower() == "verified"]

    # Drop rows missing Email
    df = df.dropna(subset=["Email"])
    df["Email"] = df["Email"].astype(str).str.strip().str.lower()

    # Deduplicate by email
    df = df.drop_duplicates(subset=["Email"], keep="first")

    # Optional: one decision-maker per company
    if one_per_company and "Company Name" in df.columns:
        df["_comp_norm"] = df["Company Name"].astype(str).str.strip().str.lower()
        df = df.drop_duplicates(subset=["_comp_norm"], keep="first")
        df = df.drop(columns=["_comp_norm"])

    # Build Buying Signal before trimming columns
    df["Buying Signal"] = df.apply(build_buying_signal, axis=1)

    # Keep only clean columns that exist in the file
    available = [c for c in KEEP_COLS.keys() if c in df.columns]
    clean_df = df[available + ["Buying Signal"]].rename(columns=KEEP_COLS)

    # Clean Country fallback (if Company Country is missing, use Country)
    if "Country" in clean_df.columns and "Country" in df.columns:
        clean_df["Country"] = clean_df["Country"].fillna(df["Country"])

    # Remove leading apostrophes Apollo adds to phone numbers or stray whitespace
    for col in clean_df.select_dtypes(include="object").columns:
        clean_df[col] = clean_df[col].astype(str).str.strip().replace("nan", "")

    if output_path is None:
        p = Path(input_path)
        output_path = p.with_name(f"{p.stem}_cleaned.csv")

    clean_df.to_csv(output_path, index=False)
    print(f"Input rows: {original_count} -> Cleaned rows: {len(clean_df)}")
    print(f"Saved to: {output_path}")
    return clean_df

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python clean_leads.py apollo-export.csv [optional_output.csv]")
        sys.exit(1)
    in_file = sys.argv[1]
    out_file = sys.argv[2] if len(sys.argv) > 2 else None
    clean_apollo_csv(in_file, out_file)