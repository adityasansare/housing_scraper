import re
import time
import pandas as pd
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from bs4 import BeautifulSoup

# ========== YOUR SCRAPING LOGIC ==========
# (You already provided these functions)
# Paste all your helper functions and parse_project_dom here
# -----------------------------------------------------------
# --- Paste your helpers (clean_whitespace, extract_unit_from_parent, etc.) ---
# --- Paste the full parse_project_dom() function exactly as you shared ---
# -----------------------------------------------------------

# ---------- Helpers ----------
def clean_whitespace(s):
    return re.sub(r'\s+', ' ', s).strip() if isinstance(s, str) else s

def looks_like_js_stub(s):
    if not s or not isinstance(s, str):
        return False
    s2 = s.strip()
    return s2.startswith("window.__") or "window.__DATA" in s2 or "window.__SSR" in s2

def ensure_cols(df, cols):
    for c in cols:
        if c not in df.columns:
            df[c] = "N/A"
    return df[cols]

# Strict unit extractor (no acres) — same as previous robust version
def extract_unit_from_parent(parent_html_text):
    if not parent_html_text:
        return None
    txt = parent_html_text.strip()
    if looks_like_js_stub(txt):
        return None
    # ignore acreage / land area
    if re.search(r'\bacre[s]?\b|\bhectare\b|\bha\b', txt, re.I):
        pass
    m = re.search(r'(\d+\s*Building[s]?\s*[-–]\s*\d+\s*unit[s]?)', txt, re.I)
    if m:
        return m.group(1).strip()
    m2 = re.search(r'(\d{1,5}\s*(?:units|unit|flats|apartments|Apts?|houses))', txt, re.I)
    if m2:
        cand = m2.group(1).strip()
        if not re.search(r'(sq\.|sqft|sq\.ft|acre|hectare)', cand, re.I):
            return cand
    m3 = re.search(r'Project\s*Size[:\s\-]*([A-Za-z0-9\-\s,]+)', txt, re.I)
    if m3:
        cand = m3.group(1).strip()
        m4 = re.search(r'([^\n]{1,80}units[^\n]{0,20}|[^\n]{1,80}Building[^\n]{0,40})', m3.group(1), re.I)
        if m4:
            return m4.group(0).strip()
        return cand
    m4 = re.search(r'(\d{1,5}\s*(?:units|flats|apartments))', txt, re.I)
    if m4:
        return m4.group(1).strip()
    return None

# Strict possession extractor — match month/year, 'Ready', Q# YYYY
def extract_possession_from_parent(parent_html_text):
    if not parent_html_text:
        return None
    txt = parent_html_text.strip()
    if looks_like_js_stub(txt):
        return None
    # Month, YYYY
    m = re.search(r'([A-Za-z]{3,9}\s*,?\s*\d{4})', txt, re.I)
    if m:
        return m.group(1).strip()
    if re.search(r'\bReady\b', txt, re.I):
        return "Ready"
    q = re.search(r'\b(Q[1-4])\s*[,]?\s*(\d{4})', txt, re.I)
    if q:
        return f"{q.group(1)} {q.group(2)}"
    m2 = re.search(r'Possession\s*[:\-\s]+\s*([A-Za-z0-9,\s]+)', txt, re.I)
    if m2:
        cand = m2.group(1).strip()
        if len(cand) < 80 and not re.search(r'Visit Now|offers', cand, re.I):
            # normalize ready phrases
            if re.search(r'\bready\b.*\b(possession|move)\b', cand, re.I) or re.search(r'\bready\b', cand, re.I):
                return "Ready"
            return cand
    return None

# Generic label/value finder (used as fallback)
def find_label_value_generic(soup, label_regex):
    candidates = soup.find_all(lambda tag: tag.name in ["div","span","p","td","li","strong"] and re.search(label_regex, tag.get_text(" ", strip=True), re.I))
    for lbl in candidates:
        parent = lbl.find_parent("td") or lbl.parent
        if parent:
            val_el = parent.find(lambda t: t.name in ["div","span","p"] and (t.get("class") and any('T_valueStyle' in c or '_h3yh40' in c or 'T_reraDescriptionStyle' in c for c in (t.get("class") or []))))
            if val_el:
                txt = val_el.get_text(" ", strip=True)
                if txt and not looks_like_js_stub(txt):
                    return clean_whitespace(txt)
            texts = [t.strip() for t in parent.find_all(string=True) if t.strip()]
            for t in texts:
                if re.search(label_regex, t, re.I):
                    continue
                if looks_like_js_stub(t):
                    continue
                if len(t) > 2:
                    return clean_whitespace(t)
        try:
            nxt = lbl.find_next_sibling()
            if nxt:
                nt = nxt.get_text(" ", strip=True)
                if nt and not looks_like_js_stub(nt):
                    return clean_whitespace(nt)
        except Exception:
            pass
        txt = lbl.get_text(" ", strip=True)
        parts = re.split(r'[:\-]\s*', txt, maxsplit=1)
        if len(parts) == 2 and not looks_like_js_stub(parts[1]):
            return parts[1].strip()
    return None

# Developer safe fallback (final regex)
def developer_fallback_from_text(full_text):
    m = re.search(
        r'\bby\s+((?!Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Ready)[A-Z][A-Za-z0-9&\-\.\s]{2,100}?(?:Developers?|Developer|Builder|Builders|Group|Realty|Constructions?|Corporation|Estates?|Enterprises?|Infra|Projects?|Properties|Homes|Associates|Company)?)\b',
        full_text,
        re.I
    )
    if m:
        return clean_whitespace(m.group(1))
    return None

# Project parsing logic (keeps all previous robust parsing, with final tweaks)
def parse_project_dom(soup, full_text, url):
    rec = {
        "Developers": "N/A",
        "Project Name": "N/A",
        "RERA No": "N/A",
        "Location": "N/A",
        "Wing": "N/A",
        "unit": "N/A",
        "BHK": "N/A",
        "Carpet Area": "N/A",
        "Rate Per Sq Ft": "N/A",
        "Price (Cr) - Sourcing": "N/A",
        "Expected Closure": "N/A",
        "Possession": "N/A",
        "Total Floors": "N/A",
        "Remarks": "N/A",
        "CTS no": "N/A",
        "Contact Person Number": "N/A",
        "Email": "N/A",
        "URL": url
    }

    # Project Name - prefer hero, else clean title/meta
    try:
        h = soup.select_one("div.css-104nq0f")
        if h and h.get_text(strip=True) and not looks_like_js_stub(h.get_text()):
            rec["Project Name"] = clean_whitespace(h.get_text(" ", strip=True))
        else:
            title_txt = ""
            if soup.title:
                title_txt = soup.title.get_text(" ", strip=True)
            if not title_txt:
                meta_desc = soup.find("meta", {"name":"description"})
                if meta_desc and meta_desc.get("content"):
                    title_txt = meta_desc.get("content")
            if title_txt:
                # strip "in <place> Mumbai - Price, Reviews & Floor Plan" and other fluff
                title_txt = re.sub(r'\s*in\s+[A-Za-z\s,]+Mumbai.*', '', title_txt, flags=re.I)
                title_txt = re.sub(r'\s*[-–]\s*Price.*', '', title_txt, flags=re.I)
                title_txt = re.sub(r'\bApartments?\s+in\s+', '', title_txt, flags=re.I)
                title_txt = re.sub(r'\s*\|.*', '', title_txt)
                rec["Project Name"] = clean_whitespace(title_txt)
    except Exception:
        pass

    # Developers
    try:
        dev_el = soup.select_one("div.css-gdymlq span[data-q='dev-name']")
        if dev_el and dev_el.get_text(strip=True) and not looks_like_js_stub(dev_el.get_text()):
            rec["Developers"] = clean_whitespace(dev_el.get_text(" ", strip=True))
        else:
            # Try element that contains 'by ' and extract
            by_tag = soup.find(lambda t: t.name in ["div","span","p"] and re.search(r'\bby\s+', t.get_text(" ", strip=True), re.I))
            if by_tag:
                m = re.search(r'\bby\s+([A-Za-z0-9&\-\.,\s]{3,120}?)\s*(?:\(|,|$)', by_tag.get_text(" ", strip=True), re.I)
                if m:
                    candidate = clean_whitespace(m.group(1))
                    # reject if candidate is a month or too short
                    if not re.match(r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Ready)$', candidate, re.I):
                        rec["Developers"] = candidate
            # meta / description fallback
            if rec["Developers"] == "N/A":
                meta_desc = soup.find("meta", {"name": "description"})
                if meta_desc and meta_desc.get("content"):
                    m = re.search(r'\bby\s+([A-Za-z0-9&\-\.,\s]{3,120}?)\s*(?:\(|,|$)', meta_desc["content"], re.I)
                    if m:
                        candidate = clean_whitespace(m.group(1))
                        if not re.match(r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Ready)$', candidate, re.I):
                            rec["Developers"] = candidate
            # final safe fallback from page text
            if rec["Developers"] == "N/A":
                dfallback = developer_fallback_from_text(full_text)
                if dfallback:
                    rec["Developers"] = dfallback
    except Exception:
        pass

    # Location (prefer hero location)
    try:
        loc = None
        loc_el = soup.select_one("div.css-wzxcye")
        if loc_el and loc_el.get_text(strip=True) and not looks_like_js_stub(loc_el.get_text()):
            loc = clean_whitespace(loc_el.get_text(" ", strip=True))
        if not loc:
            addr_el = soup.select_one("span[data-q='address'], div[data-q='address']")
            if addr_el and addr_el.get_text(strip=True) and not looks_like_js_stub(addr_el.get_text()):
                loc = clean_whitespace(addr_el.get_text(" ", strip=True))
        if not loc:
            m = re.search(r'in\s+([A-Za-z0-9\-,\s]+Mumbai)', full_text[:4000], re.I)
            if m:
                loc = m.group(1).strip()
        if not loc:
            og = soup.find("meta", {"property":"og:description"})
            if og and og.get("content"):
                m2 = re.search(r'in\s+([A-Za-z0-9\-,\s]+Mumbai)', og.get("content"), re.I)
                if m2:
                    loc = m2.group(1).strip()
        if loc and not looks_like_js_stub(loc):
            rec["Location"] = loc
    except Exception:
        pass

    # RERA
    try:
        rera_el = soup.select_one("span.T_reraDescriptionStyle")
        if rera_el and rera_el.get_text(strip=True) and not looks_like_js_stub(rera_el.get_text()):
            rec["RERA No"] = rera_el.get_text(strip=True).upper()
        else:
            m = re.search(r'(P\d{6,14})', full_text, re.I)
            if m:
                rec["RERA No"] = m.group(1).upper()
    except Exception:
        pass

    # Wing
    try:
        w = find_label_value_generic(soup, r'\bWing\b')
        if w and not looks_like_js_stub(w):
            rec["Wing"] = w
    except Exception:
        pass

    # Unit (Project Size) - focused extraction inside parent td
    try:
        unit_val = None
        labels = soup.find_all(lambda tag: tag.name in ["div","span","p","td","li","strong"] and re.search(r'Project\s*Size|Project\s*size|Units\b|Unit[s]?\b|Building[s]?', tag.get_text(" ",strip=True), re.I))
        for lbl in labels:
            parent = lbl.find_parent("td") or lbl.parent
            parent_text = parent.get_text(" ", strip=True) if parent else lbl.get_text(" ", strip=True)
            candidate = extract_unit_from_parent(parent_text)
            if candidate:
                unit_val = candidate
                break
            if parent:
                val_el = parent.find(lambda t: t.name in ["div","span","p"] and (t.get("class") and any('T_valueStyle' in c or '_h3yh40' in c for c in (t.get("class") or []))))
                if val_el:
                    cand2 = extract_unit_from_parent(val_el.get_text(" ", strip=True))
                    if cand2:
                        unit_val = cand2
                        break
        if not unit_val:
            m_unit = re.search(r'(\d+\s*Building[s]?\s*[-–]\s*\d+\s*unit[s]?)', full_text, re.I)
            if m_unit:
                unit_val = m_unit.group(1).strip()
        if unit_val:
            rec["unit"] = clean_whitespace(unit_val)
    except Exception:
        pass

    # BHK
    try:
        bhk_list = []
        cfg_el = soup.find(lambda tag: tag.name in ["div","section","ul","li"] and re.search(r'Configurations|configuration|BHK', tag.get_text(" ",strip=True), re.I))
        if cfg_el:
            bhk_list = re.findall(r'(\d+(?:\.\d+)?)\s*BHK', cfg_el.get_text(" ", strip=True), re.I)
        if not bhk_list:
            bhk_list = re.findall(r'(\d+(?:\.\d+)?)\s*BHK', full_text, re.I)
        if bhk_list:
            ints = sorted({str(int(float(x))) for x in bhk_list}, key=lambda x:int(x))
            rec["BHK"] = ", ".join(ints) + " BHK"
    except Exception:
        pass

    # Carpet Area
    try:
        m_area = re.search(r'(\d{2,4}(?:\.\d+)?)\s*[-–]\s*(\d{2,4}(?:\.\d+)?)\s*(?:sq\.?\s*ft|sqft|square feet)', full_text, re.I)
        if m_area:
            rec["Carpet Area"] = f"{m_area.group(1)} - {m_area.group(2)} sqft"
        else:
            m_area2 = re.search(r'(\d{2,4}(?:\.\d+)?)\s*(?:sq\.?\s*ft|sqft|square feet)', full_text, re.I)
            if m_area2:
                rec["Carpet Area"] = f"{m_area2.group(1)} sqft"
    except Exception:
        pass

    # Rate Per Sq Ft
    try:
        m_rate = re.search(r'Avg\.?\s*Price[:\s]*([\d\.]+\s*K\s*/\s*sq\.?ft)', full_text, re.I) or \
                 re.search(r'([\d\.]+\s*K)\s*/\s*sq\.?ft', full_text, re.I) or \
                 re.search(r'₹\s*([\d,\.]+)\s*/\s*sq\.?ft', full_text, re.I)
        if m_rate:
            rv = m_rate.group(1).strip()
            if re.search(r'K', rv, re.I):
                rec["Rate Per Sq Ft"] = rv + " /sq.ft"
            else:
                rec["Rate Per Sq Ft"] = "₹" + rv + "/sq.ft"
    except Exception:
        pass

    # Price ranges
    try:
        m_price = re.search(r'([\d\.,]+)\s*(?:Cr|Crore|Cr\.)\s*[-–]\s*([\d\.,]+)\s*(?:Cr|Crore|Cr\.)', full_text, re.I)
        if m_price:
            rec["Price (Cr) - Sourcing"] = f"{m_price.group(1)} - {m_price.group(2)}"
        else:
            cfg_prices = re.findall(r'(\d+\s*BHK.*?)?([\d\.,]+\s*(?:Cr|Crore|Lac|L))\s*[-–]\s*([\d\.,]+\s*(?:Cr|Crore|Lac|L))', full_text, re.I)
            if cfg_prices:
                parts=[]
                for a,b,c in cfg_prices:
                    label = a.strip() if a and a.strip() else ""
                    parts.append((label + " " + b + " - " + c).strip())
                rec["Price (Cr) - Sourcing"] = " | ".join(parts)
    except Exception:
        pass

    # Expected Closure (generic)
    try:
        exp_val = find_label_value_generic(soup, r'Expected\s+Closure|Expected Closure')
        if exp_val and not looks_like_js_stub(exp_val):
            rec["Expected Closure"] = exp_val
    except Exception:
        pass

    # Possession - focused
    try:
        poss_val = None
        labels = soup.find_all(lambda tag: tag.name in ["div","span","p","td","li","strong"] and re.search(r'Possession\b|Possession\s*Starts|Possession\s*Start', tag.get_text(" ",strip=True), re.I))
        for lbl in labels:
            parent = lbl.find_parent("td") or lbl.parent
            parent_text = parent.get_text(" ", strip=True) if parent else lbl.get_text(" ", strip=True)
            candidate = extract_possession_from_parent(parent_text)
            if candidate:
                poss_val = candidate
                break
            if parent:
                val_el = parent.find(lambda t: t.name in ["div","span","p"] and (t.get("class") and any('T_valueStyle' in c or '_h3yh40' in c for c in (t.get("class") or []))))
                if val_el:
                    cand2 = extract_possession_from_parent(val_el.get_text(" ", strip=True))
                    if cand2:
                        poss_val = cand2
                        break
        if not poss_val:
            mpos = re.search(r'Possession\s*[-:]\s*([A-Za-z]{3,9}\s*,?\s*\d{4}|Ready)', full_text, re.I)
            if mpos:
                poss_val = mpos.group(1).strip()
        # normalize ready phrases
        if poss_val and re.search(r'\bready\b', poss_val, re.I):
            poss_val = "Ready"
        if poss_val:
            rec["Possession"] = clean_whitespace(poss_val)
    except Exception:
        pass

    # Total Floors
    try:
        mf = re.search(r'(\d{1,2})\s*(?:floors|storeys|storey)', full_text, re.I)
        if mf:
            rec["Total Floors"] = mf.group(1)
    except Exception:
        pass

    # CTS no
    try:
        mcts = re.search(r'CTS\s*(?:No|Number)?[:\s]*([A-Za-z0-9\-\/]+)', full_text, re.I)
        if mcts:
            rec["CTS no"] = mcts.group(1).strip()
    except Exception:
        pass

    # Contact & Email
    try:
        tel = None
        tel_link = soup.find("a", href=re.compile(r"tel:", re.I))
        if tel_link:
            tel = tel_link.get_text(strip=True) or re.sub(r'\D','', tel_link.get('href',''))
        if not tel:
            mt = re.search(r'(\+91[-\s]?\d{10}|\b\d{10}\b)', full_text)
            if mt:
                tel = mt.group(1)
        if tel:
            rec["Contact Person Number"] = tel
    except Exception:
        pass

    try:
        mail = None
        mail_link = soup.find("a", href=re.compile(r"mailto:", re.I))
        if mail_link:
            mail = mail_link.get("href","").replace("mailto:","").strip() or mail_link.get_text(strip=True)
        if not mail:
            mm = re.search(r'([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})', full_text)
            if mm:
                mail = mm.group(1)
        if mail:
            rec["Email"] = mail
    except Exception:
        pass

    # Remarks
    try:
        og = soup.find("meta", {"property":"og:description"})
        if og and og.get("content"):
            rec["Remarks"] = og.get("content")[:300]
        else:
            meta = soup.find("meta", {"name":"description"})
            if meta and meta.get("content"):
                rec["Remarks"] = meta.get("content")[:300]
            else:
                p = soup.find("p")
                if p and p.get_text(strip=True):
                    rec["Remarks"] = p.get_text(" ", strip=True)[:300]
    except Exception:
        pass

    # final cleanup
    for k,v in rec.items():
        if v is None or (isinstance(v,str) and v.strip()==""):
            rec[k] = "N/A"
    return rec


# ---------- Scraper Setup ----------
def init_driver(headless=True):
    chrome_options = Options()
    chrome_options.add_argument("--start-maximized")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--window-size=1920,1080")
    if headless:
        chrome_options.add_argument("--headless=new")
    service = Service()
    driver = webdriver.Chrome(service=service, options=chrome_options)
    return driver


# ---------- Infinite Scroll + URL Extraction ----------
def get_all_project_urls(driver, start_url, scroll_pause=2, max_scrolls=60):
    driver.get(start_url)
    time.sleep(5)

    last_height = driver.execute_script("return document.body.scrollHeight")
    urls = set()
    scrolls = 0

    while scrolls < max_scrolls:
        # Scroll to bottom
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(scroll_pause)

        # Wait for new content
        new_height = driver.execute_script("return document.body.scrollHeight")

        # Extract URLs
        project_links = driver.find_elements(By.CSS_SELECTOR, "a[href*='/in/buy/projects/']")
        for link in project_links:
            href = link.get_attribute("href")
            if href and "projects" in href and href.startswith("https://housing.com"):
                urls.add(href.split("?")[0])

        print(f"Scroll {scrolls+1}/{max_scrolls} — Found {len(urls)} unique project URLs")

        # Stop if no more scroll
        if new_height == last_height:
            print("🔹 Reached end of listings.")
            break
        last_height = new_height
        scrolls += 1

    return list(urls)


# ---------- Project Scraping ----------
def scrape_project_details(driver, urls):
    data = []
    for idx, url in enumerate(urls, 1):
        try:
            driver.get(url)
            time.sleep(3)
            html = driver.page_source
            soup = BeautifulSoup(html, "html.parser")
            full_text = soup.get_text(" ", strip=True)
            record = parse_project_dom(soup, full_text, url)
            data.append(record)
            print(f"[{idx}/{len(urls)}] ✅ Scraped: {record['Project Name']}")
        except Exception as e:
            print(f"[{idx}/{len(urls)}] ❌ Error scraping {url}: {e}")
    return data


# ---------- Main Runner ----------
def main():
    start_url = "https://housing.com/in/buy/searches/BQ0P17i3kgdy9jra5al4"
    output_file = "mumbai_projects.csv"

    print("🚀 Starting Housing.com scraper...")
    driver = init_driver(headless=False)

    try:
        print("🔸 Scrolling to collect project URLs...")
        urls = get_all_project_urls(driver, start_url)
        print(f"✅ Total URLs collected: {len(urls)}")

        print("🔸 Scraping project details...")
        results = scrape_project_details(driver, urls)

        print("💾 Saving to CSV...")
        df = pd.DataFrame(results)
        df.to_csv(output_file, index=False, encoding="utf-8-sig")

        print(f"🎉 Done! Saved {len(df)} records to {output_file}")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()
