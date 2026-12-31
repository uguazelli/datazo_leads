from app.pipeline.hygiene import (
    clean_company_name,
    clean_person_name,
    clean_title,
    normalize_domain,
    normalize_email,
    normalize_linkedin,
)


def test_clean_company_name_suffixes_and_case():
    assert clean_company_name("STACKRELAY INC.") == "Stackrelay"
    assert clean_company_name("Northstar Paid Media LLC") == "Northstar Paid Media"
    assert clean_company_name("Apex Commercial HVAC Ltda.") == "Apex Commercial HVAC"
    assert clean_company_name("Veloce Logística S.A.") == "Veloce Logística"
    assert clean_company_name("TechFlow GmbH") == "TechFlow"
    assert clean_company_name("Acme Corp., LLC") == "Acme"
    assert clean_company_name("🚀 CloudHarbor Inc.") == "CloudHarbor"


def test_clean_person_name_emojis_pronouns_credentials():
    f, l, full = clean_person_name("MARCUS", "CHEN 🚀")
    assert (f, l, full) == ("Marcus", "Chen", "Marcus Chen")

    f, l, full = clean_person_name("Hannah", "Brooks (she/her)")
    assert full == "Hannah Brooks"

    f, l, full = clean_person_name("David", "Alvarez, MBA PhD")
    assert full == "David Alvarez"

    f, l, full = clean_person_name("Ana Paula", "DE SOUZA")
    assert full == "Ana Paula de Souza"

    f, l, full = clean_person_name("Liam", "O'BRIEN")
    assert full == "Liam O'Brien"


def test_clean_title_preserves_acronyms():
    assert clean_title("VP OF SALES") == "VP of Sales"
    assert clean_title("HEAD OF REVOPS") == "Head of RevOps"
    assert clean_title("cto & co-founder") == "CTO & Co-Founder"
    assert clean_title("Senior B2B SaaS AE 🔥") == "Senior B2B SaaS AE"


def test_normalize_domain_and_freemail_fallback():
    assert normalize_domain("https://www.StackRelay.io/about", "") == "stackrelay.io"
    assert normalize_domain("northstarpaid.com", "") == "northstarpaid.com"
    assert normalize_domain("", "ana@velocelog.com.br") == "velocelog.com.br"
    # Freemail should not become a company domain
    assert normalize_domain("", "person@gmail.com") == ""
    assert normalize_domain("", "person@hotmail.com") == ""


def test_normalize_email_and_linkedin():
    assert normalize_email("  Alice@Acme.COM ") == "alice@acme.com"
    assert normalize_email("not-an-email") == ""
    assert normalize_linkedin("linkedin.com/in/mchen-sales/") == "https://linkedin.com/in/mchen-sales"
    assert normalize_linkedin("https://www.linkedin.com/in/hannahbrooks?trk=foo") == "https://linkedin.com/in/hannahbrooks"
    assert normalize_linkedin("https://twitter.com/foo") == ""
