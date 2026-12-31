import pandas as pd
import sys
from pathlib import Path

SIGNAL_TECHS = [
    "hubspot", "salesforce", "pipedrive", "zoho", "marketo",
    "google ads", "linkedin ads", "facebook pixel", "adroll",
    "youtube ads", "klaviyo", "intercom", "calendly", "stripe",
    "shopify", "webflow", "wordpress", "leadfeeder", "apollo.io",
    "sendgrid", "mailchimp", "zendesk", "brevo", "callrail"
]

COUNTRY_MAP = {
    "united states": "US",
    "united kingdom": "GB",
    "canada": "CA",
    "australia": "AU",
    "brazil": "BR",
    "argentina": "AR",
    "south africa": "ZA",
    "serbia": "RS",
    "united arab emirates": "AE",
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

def clean_phone(val):
    if pd.isna(val):
        return ""
    return str(val).strip().lstrip("'")

def build_notes(row):
    parts = []
    if pd.notna(row.get("Person Linkedin Url")):
        parts.append(f"LinkedIn: {row['Person Linkedin Url']}")
    if pd.notna(row.get("# Employees")):
        parts.append(f"Employees: {row['# Employees']}")
    if pd.notna(row.get("Industry")):
        parts.append(f"Industry: {row['Industry']}")
    if pd.notna(row.get("Primary Email Catch-all Status")):
        parts.append(f"Email Catch-all: {row['Primary Email Catch-all Status']}")

    funding_amt = format_money(row.get("Latest Funding Amount"))
    funding_type = row.get("Latest Funding")
    raised_at = str(row.get("Last Raised At", ""))[:7]
    if funding_amt and pd.notna(funding_type):
        date_str = f" ({raised_at})" if len(raised_at) == 7 else ""
        parts.append(f"Funding: {funding_amt} {funding_type}{date_str}")

    rev = format_money(row.get("Annual Revenue"))
    if rev:
        parts.append(f"Est. Revenue: {rev}")

    tech_raw = str(row.get("Technologies", "")).lower()
    if tech_raw and tech_raw != "nan":
        matched = [t.title() for t in SIGNAL_TECHS if t in tech_raw]
        if matched:
            parts.append("Tech: " + ", ".join(dict.fromkeys(matched[:6])))

    return "\n".join(parts)

def apollo_to_odoo(input_path, output_path=None, verified_only=True, one_per_company=True, prefix="datazo_lead"):
    df = pd.read_csv(input_path)
    original_count = len(df)

    if verified_only and "Email Status" in df.columns:
        df = df[df["Email Status"].astype(str).str.strip().str.lower() == "verified"]

    df = df.dropna(subset=["Email"])
    df["Email"] = df["Email"].astype(str).str.strip().str.lower()
    df = df.drop_duplicates(subset=["Email"], keep="first")

    if one_per_company and "Company Name" in df.columns:
        df["_comp_norm"] = df["Company Name"].astype(str).str.strip().str.lower()
        df = df.drop_duplicates(subset=["_comp_norm"], keep="first")
        df = df.drop(columns=["_comp_norm"])

    df = df.reset_index(drop=True)

    def get_country(row):
        raw = str(row.get("Company Country") or row.get("Country") or "").strip().lower()
        if raw in COUNTRY_MAP:
            return COUNTRY_MAP[raw]
        return row.get("Company Country") or row.get("Country") or ""

    odoo_df = pd.DataFrame({
        "External ID": [f"{prefix}_{i+1}" for i in range(len(df))],
        "Name": [f"{r.get('Company Name', 'Lead')} - Datazo Outreach" for _, r in df.iterrows()],
        "Company Name": df["Company Name"].fillna("") if "Company Name" in df.columns else "",
        "Contact Name": (df["First Name"].fillna("").astype(str).str.strip() + " " + df["Last Name"].fillna("").astype(str).str.strip()).str.strip(),
        "Email": df["Email"],
        "Job Position": df["Title"].fillna("") if "Title" in df.columns else "",
        "Phone": [clean_phone(r.get("Corporate Phone") or r.get("Company Phone") or r.get("Work Direct Phone")) for _, r in df.iterrows()],
        "Mobile": [clean_phone(r.get("Mobile Phone")) for _, r in df.iterrows()],
        "LinkedIn": df["Person Linkedin Url"].fillna("").astype(str).str.strip() if "Person Linkedin Url" in df.columns else "",
        "Street": df["Company Address"].fillna("") if "Company Address" in df.columns else "",
        "Street2": "",
        "City": df["Company City"].fillna(df["City"]) if "Company City" in df.columns and "City" in df.columns else df.get("City", ""),
        "State": df["Company State"].fillna(df["State"]) if "Company State" in df.columns and "State" in df.columns else df.get("State", ""),
        "Zip": "",
        "Country": [get_country(r) for _, r in df.iterrows()],
        "Website": df["Website"].fillna("") if "Website" in df.columns else "",
        "Notes": [build_notes(r) for _, r in df.iterrows()],
    })

    if output_path is None:
        p = Path(input_path)
        output_path = p.with_name(f"{p.stem}_odoo_import.csv")

    odoo_df.to_csv(output_path, index=False)
    print(f"Input rows: {original_count} -> Odoo-ready rows: {len(odoo_df)}")
    print(f"Saved to: {output_path}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python apollo_to_odoo.py apollo-export.csv [optional_output.csv]")
        sys.exit(1)
    in_file = sys.argv[1]
    out_file = sys.argv[2] if len(sys.argv) > 2 else None
    apollo_to_odoo(in_file, out_file)