import re
import pandas as pd

# Load your CSV
df = pd.read_csv("mumbai_projects.csv")

def extract_possession_from_remarks(remarks):
    if not isinstance(remarks, str):
        return "N/A"
    
    # Try to find “Possession - <month>, <year>” or “Possession - Ready”
    m = re.search(r'Possession\s*[-:–]\s*([A-Za-z]{3,9}\s*,?\s*\d{4}|Ready)', remarks, re.I)
    if m:
        return m.group(1).strip().replace(",", "")
    
    # Sometimes pattern might be just "Possession - <year>"
    m2 = re.search(r'Possession\s*[-:–]\s*(\d{4})', remarks, re.I)
    if m2:
        return m2.group(1).strip()
    
    return "N/A"

# Apply to the Remarks column
df["Possession_from_Remarks"] = df["Remarks"].apply(extract_possession_from_remarks)

# Optional: Replace old column if you want
df["Possession"] = df["Possession_from_Remarks"].where(df["Possession_from_Remarks"] != "N/A", df["Possession"])

# Drop helper column
df.drop(columns=["Possession_from_Remarks"], inplace=True)

# Save new version
df.to_csv("mumbai_projects_fixed.csv", index=False, encoding="utf-8-sig")

print("✅ Updated possessions extracted and saved to mumbai_projects_fixed.csv")
