import copy
import io
import os
import re
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

PERSIAN_ALPHABET = [
    "الف", "ب", "پ", "ت", "ث", "ج", "چ", "ح", "خ", "د", "ذ",
    "ر", "ز", "ژ", "س", "ش", "ص", "ض", "ط", "ظ", "ع", "غ",
    "ف", "ق", "ک", "گ", "ل", "م", "ن", "و", "ه", "ی",
]

PURE_LETTERS = set(PERSIAN_ALPHABET) | {"ا", "آ"}

CHAR_TO_ORDER = {
    "آ": 0, "ا": 0, "أ": 0, "إ": 0,
    "ب": 1, "پ": 2, "ت": 3, "ث": 4,
    "ج": 5, "چ": 6, "ح": 7, "خ": 8,
    "د": 9, "ذ": 10, "ر": 11, "ز": 12, "ژ": 13,
    "س": 14, "ش": 15, "ص": 16, "ض": 17,
    "ط": 18, "ظ": 19, "ع": 20, "غ": 21,
    "ف": 22, "ق": 23, "ک": 24, "گ": 25,
    "ل": 26, "م": 27, "ن": 28, "و": 29, "ؤ": 29,
    "ه": 30, "ة": 30, "ی": 31, "ئ": 31,
}

LEAF_TAGS = {
    "Placemark",
    "NetworkLink",
    "GroundOverlay",
    "ScreenOverlay",
    "PhotoOverlay",
}

STYLE_TAGS = {"Style", "StyleMap", "Schema"}
STYLE_PRE_LINE_TAGS = {"IconStyle", "LabelStyle"}
PLACEMARK_POST_STYLE_TAGS = {
    "Region",
    "ExtendedData",
    "Point",
    "LineString",
    "LinearRing",
    "Polygon",
    "MultiGeometry",
    "Model",
    "Track",
    "MultiTrack",
}

KNOWN_PREFIX_URIS = {
    "gx": "http://www.google.com/kml/ext/2.2",
    "kml": "http://www.opengis.net/kml/2.2",
    "atom": "http://www.w3.org/2005/Atom",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "xal": "urn:oasis:names:tc:ciq:xsdschema:xAL:2.0",
    "xlink": "http://www.w3.org/1999/xlink",
}

# تنظیمات ظاهری خط مرز زمین‌ها (فرمت رنگ KML به صورت AABBGGRR است)
PARCEL_LINE_COLOR = "ff0000ff"  # قرمز کاملاً مات
PARCEL_LINE_WIDTH = "2"

UNCLASSIFIED_FOLDER_NAME = "سایر (بدون نام مالک)"

DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
PERSIAN_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
PARENS_RE = re.compile(r"\([^)]*\)")
RED_STYLE_SUFFIX_RE = re.compile(r"_red_w2(?:_\d+)?$")


def normalize_persian(text: str) -> str:
    if not text:
        return ""
    text = DIACRITICS_RE.sub("", text)
    text = (
        text.replace("\u064a", "ی")   # ي
        .replace("\u0649", "ی")       # ى
        .replace("\u06a9", "ک")       # ک
        .replace("\u0643", "ک")       # ك
        .replace("\u0629", "ه")       # ة
        .replace("\u06c0", "ه")       # هٔ
        .replace("\u200c", " ")       # نیم‌فاصله
        .replace("\u00a0", " ")       # فاصله نشکن
    )
    return re.sub(r"\s+", " ", text).strip()


def is_alphabet_folder_name(name: str) -> bool:
    """تشخیص پوشه‌های الفبایی قبلی مثل 'الف'، 'ب پ ت ث' یا 'دذرزژ'"""
    norm = normalize_persian(name)
    if not norm:
        return False
    tokens = norm.split(" ")
    if all(tok in PURE_LETTERS for tok in tokens):
        return True
    if len(tokens) == 1 and len(norm) >= 2:
        orders = [CHAR_TO_ORDER.get(ch) for ch in norm]
        if all(o is not None for o in orders):
            return all(orders[i + 1] == orders[i] + 1 for i in range(len(orders) - 1))
    return False


def is_ownership_folder_name(name: str) -> bool:
    return "حد مالکیت" in normalize_persian(name)


def extract_last_name(full_name: str) -> str:
    """استخراج نام خانوادگی از ساختار (نام + نام خانوادگی)"""
    cleaned = normalize_persian(PARENS_RE.sub(" ", full_name))
    parts = [p for p in cleaned.split(" ") if PERSIAN_CHAR_RE.search(p)]
    if parts:
        return parts[-1]
    raw_parts = cleaned.split(" ")
    return raw_parts[-1] if raw_parts else ""


def get_letter_folder(last_name: str) -> str:
    if not last_name:
        return UNCLASSIFIED_FOLDER_NAME
    idx = CHAR_TO_ORDER.get(last_name[0])
    if idx is not None:
        return PERSIAN_ALPHABET[idx]
    return UNCLASSIFIED_FOLDER_NAME


def persian_sort_key(text: str) -> Tuple[int, ...]:
    cleaned = normalize_persian(text)
    return tuple(CHAR_TO_ORDER.get(ch, 100 + ord(ch)) for ch in cleaned)


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def find_child(elem: ET.Element, target_tag: str) -> Optional[ET.Element]:
    for child in elem:
        if strip_ns(child.tag) == target_tag:
            return child
    return None


def child_text(elem: ET.Element, target_tag: str) -> str:
    child = find_child(elem, target_tag)
    if child is not None and child.text:
        return child.text.strip()
    return ""


def _unique_style_id(base_id: str, used_ids: Set[str]) -> str:
    candidate = f"{base_id}_red_w2"
    counter = 2
    while candidate in used_ids:
        candidate = f"{base_id}_red_w2_{counter}"
        counter += 1
    used_ids.add(candidate)
    return candidate


def _style_matches_target(style_el: ET.Element) -> bool:
    line_style = find_child(style_el, "LineStyle")
    if line_style is None:
        return False
    color_el = find_child(line_style, "color")
    width_el = find_child(line_style, "width")
    if color_el is None or width_el is None:
        return False
    if (color_el.text or "").strip().lower() != PARCEL_LINE_COLOR.lower():
        return False
    color_mode_el = find_child(line_style, "colorMode")
    if color_mode_el is not None and (color_mode_el.text or "").strip().lower() == "random":
        return False
    try:
        if float((width_el.text or "").strip()) != float(PARCEL_LINE_WIDTH):
            return False
    except ValueError:
        return False
    poly_style = find_child(style_el, "PolyStyle")
    if poly_style is not None:
        outline_el = find_child(poly_style, "outline")
        if outline_el is not None and (outline_el.text or "").strip() == "0":
            return False
    return True


def _style_map_matches_target(
    style_map_el: ET.Element, style_by_id: Dict[str, ET.Element]
) -> bool:
    found_any = False
    for pair in style_map_el:
        if strip_ns(pair.tag) != "Pair":
            continue
        pair_style = find_child(pair, "Style")
        pair_url = find_child(pair, "styleUrl")
        if pair_style is not None:
            found_any = True
            if not _style_matches_target(pair_style):
                return False
        elif pair_url is not None:
            ref = (pair_url.text or "").strip()
            if ref.startswith("#"):
                target = style_by_id.get(ref[1:])
                if target is None or not _style_matches_target(target):
                    return False
                found_any = True
    return found_any


def _update_style_element(style_el: ET.Element, ns: str):
    """تغییر رنگ لاین به قرمز و ضخامت آن به ۲ با حفظ سایر ویژگی‌های استایل"""
    line_style = find_child(style_el, "LineStyle")
    if line_style is None:
        line_style = ET.Element(f"{{{ns}}}LineStyle")
        insert_at = 0
        for idx, child in enumerate(style_el):
            if strip_ns(child.tag) in STYLE_PRE_LINE_TAGS:
                insert_at = idx + 1
            else:
                break
        style_el.insert(insert_at, line_style)

    color_el = find_child(line_style, "color")
    if color_el is None:
        color_el = ET.Element(f"{{{ns}}}color")
        line_style.insert(0, color_el)
    color_el.text = PARCEL_LINE_COLOR

    color_mode_el = find_child(line_style, "colorMode")
    if color_mode_el is not None and (color_mode_el.text or "").strip().lower() == "random":
        color_mode_el.text = "normal"

    width_el = find_child(line_style, "width")
    if width_el is None:
        width_el = ET.Element(f"{{{ns}}}width")
        insert_at = 0
        for idx, child in enumerate(line_style):
            if strip_ns(child.tag) in ("color", "colorMode"):
                insert_at = idx + 1
            else:
                break
        line_style.insert(insert_at, width_el)
    width_el.text = PARCEL_LINE_WIDTH

    poly_style = find_child(style_el, "PolyStyle")
    if poly_style is not None:
        outline_el = find_child(poly_style, "outline")
        if outline_el is not None and (outline_el.text or "").strip() == "0":
            outline_el.text = "1"


def _insert_inline_style(placemark: ET.Element, ns: str):
    style_el = ET.Element(f"{{{ns}}}Style")
    _update_style_element(style_el, ns)
    insert_at = len(placemark)
    for idx, child in enumerate(placemark):
        if strip_ns(child.tag) in PLACEMARK_POST_STYLE_TAGS:
            insert_at = idx
            break
    placemark.insert(insert_at, style_el)


def _insert_styles_into_doc(doc: ET.Element, style_elements: List[ET.Element]):
    if not style_elements:
        return
    insert_at = len(doc)
    for idx, child in enumerate(doc):
        if strip_ns(child.tag) == "Folder" or strip_ns(child.tag) in LEAF_TAGS:
            insert_at = idx
            break
    for offset, style_el in enumerate(style_elements):
        doc.insert(insert_at + offset, style_el)


def _apply_parcel_boundary_styles(
    doc: ET.Element, target_items: List[ET.Element], ns: str
) -> List[ET.Element]:
    """اعمال خط مرز قرمز با ضخامت ۲ فقط روی قطعات زمین بدون دستکاری استایل لایه‌های نامرتبط"""
    used_ids: Set[str] = set()
    style_by_id: Dict[str, ET.Element] = {}
    style_map_by_id: Dict[str, ET.Element] = {}

    for child in doc:
        elem_id = child.attrib.get("id")
        if elem_id:
            used_ids.add(elem_id)
            tag = strip_ns(child.tag)
            if tag == "Style":
                style_by_id[elem_id] = child
            elif tag == "StyleMap":
                style_map_by_id[elem_id] = child

    for elem in doc.iter():
        elem_id = elem.attrib.get("id")
        if not elem_id:
            continue
        used_ids.add(elem_id)
        tag = strip_ns(elem.tag)
        if tag == "Style" and elem_id not in style_by_id:
            style_by_id[elem_id] = elem
        elif tag == "StyleMap" and elem_id not in style_map_by_id:
            style_map_by_id[elem_id] = elem

    cloned_styles: Dict[str, str] = {}
    cloned_style_maps: Dict[str, str] = {}
    new_style_elements: List[ET.Element] = []

    def get_or_clone_style(orig_id: str) -> Optional[str]:
        if orig_id in cloned_styles:
            return cloned_styles[orig_id]
        orig_el = style_by_id.get(orig_id)
        if orig_el is None:
            return None
        if RED_STYLE_SUFFIX_RE.search(orig_id) and _style_matches_target(orig_el):
            cloned_styles[orig_id] = orig_id
            return orig_id
        new_id = _unique_style_id(orig_id, used_ids)
        new_el = copy.deepcopy(orig_el)
        new_el.set("id", new_id)
        _update_style_element(new_el, ns)
        new_style_elements.append(new_el)
        cloned_styles[orig_id] = new_id
        return new_id

    def get_or_clone_style_map(orig_id: str) -> Optional[str]:
        if orig_id in cloned_style_maps:
            return cloned_style_maps[orig_id]
        orig_el = style_map_by_id.get(orig_id)
        if orig_el is None:
            return None
        if RED_STYLE_SUFFIX_RE.search(orig_id) and _style_map_matches_target(orig_el, style_by_id):
            cloned_style_maps[orig_id] = orig_id
            return orig_id
        new_id = _unique_style_id(orig_id, used_ids)
        new_el = copy.deepcopy(orig_el)
        new_el.set("id", new_id)
        for pair in new_el:
            if strip_ns(pair.tag) != "Pair":
                continue
            pair_url = find_child(pair, "styleUrl")
            if pair_url is not None:
                ref = (pair_url.text or "").strip()
                if ref.startswith("#"):
                    cloned_target = get_or_clone_style(ref[1:])
                    if cloned_target:
                        pair_url.text = f"#{cloned_target}"
            pair_style = find_child(pair, "Style")
            if pair_style is not None:
                _update_style_element(pair_style, ns)
        new_style_elements.append(new_el)
        cloned_style_maps[orig_id] = new_id
        return new_id

    for item in target_items:
        if strip_ns(item.tag) != "Placemark":
            continue
        inline_style = find_child(item, "Style")
        style_url_el = find_child(item, "styleUrl")

        if style_url_el is not None:
            ref = (style_url_el.text or "").strip()
            if ref.startswith("#"):
                ref_id = ref[1:]
                if ref_id in style_by_id:
                    new_id = get_or_clone_style(ref_id)
                    if new_id:
                        style_url_el.text = f"#{new_id}"
                elif ref_id in style_map_by_id:
                    new_id = get_or_clone_style_map(ref_id)
                    if new_id:
                        style_url_el.text = f"#{new_id}"
                elif inline_style is None:
                    _insert_inline_style(item, ns)

        if inline_style is not None:
            _update_style_element(inline_style, ns)
        elif style_url_el is None:
            _insert_inline_style(item, ns)

    return new_style_elements


def _sanitize_kml_xml(raw_bytes: bytes) -> bytes:
    """تعریف خودکار پیشوندهای تعریف‌نشده (unbound prefix) در تگ ریشه KML"""
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1256", errors="replace")

    text = re.sub(
        r'(<\?xml\b[^>]*\bencoding\s*=\s*)(["\'])[^"\']+\2',
        r'\1"UTF-8"',
        text,
        count=1,
        flags=re.IGNORECASE,
    )

    # پیدا کردن موقعیت تگ ریشه (رد شدن از هدر XML و کامنت‌ها)
    pos = 0
    n = len(text)
    while pos < n:
        ws = re.match(r"\s+", text[pos:])
        if ws:
            pos += ws.end()
            continue
        if text.startswith("<?", pos):
            end = text.find("?>", pos + 2)
            if end == -1:
                break
            pos = end + 2
            continue
        if text.startswith("<!--", pos):
            end = text.find("-->", pos + 4)
            if end == -1:
                break
            pos = end + 3
            continue
        if text.startswith("<!", pos):
            end = text.find(">", pos + 2)
            if end == -1:
                break
            pos = end + 1
            continue
        break

    gt_idx = text.find(">", pos)
    if pos >= n or gt_idx == -1 or text[pos] != "<":
        return text.encode("utf-8")

    root_tag = text[pos : gt_idx + 1]
    root_declared = set(re.findall(r"\bxmlns:([A-Za-z_][\w.-]*)\s*=", root_tag))

    # اسکن کل فایل (به‌جز CDATA و کامنت‌ها) برای پیدا کردن پیشوندهای استفاده‌شده
    scan_text = re.sub(r"<!\[CDATA\[.*?\]\]>", "", text, flags=re.DOTALL)
    scan_text = re.sub(r"<!--.*?-->", "", scan_text, flags=re.DOTALL)

    used_prefixes: Set[str] = set(
        re.findall(r"</?([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*", scan_text)
    )
    for tag_match in re.finditer(r"<(?![/?!])[^>]+>", scan_text):
        tag_body = re.sub(r'"[^"]*"|\'[^\']*\'', "", tag_match.group(0))
        used_prefixes.update(
            re.findall(r"\s([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*\s*=", tag_body)
        )

    missing = used_prefixes - root_declared - {"xml", "xmlns"}
    if missing:
        file_uris = dict(
            re.findall(
                r'\bxmlns:([A-Za-z_][\w.-]*)\s*=\s*["\']([^"\']+)["\']', scan_text
            )
        )
        decls = " ".join(
            f'xmlns:{p}="{file_uris.get(p) or KNOWN_PREFIX_URIS.get(p) or f"http://local.kml/ns/{p}"}"'
            for p in sorted(missing)
        )
        insert_pos = gt_idx - 1 if text[gt_idx - 1] == "/" else gt_idx
        text = f"{text[:insert_pos]} {decls}{text[insert_pos:]}"

    return text.encode("utf-8")


def _register_namespaces(raw_bytes: bytes) -> str:
    """ثبت namespaceهای اصلی فایل (مثل gx و atom) برای حفظ سازگاری XML در Google Earth"""
    default_ns = "http://www.opengis.net/kml/2.2"
    seen_uris: Set[str] = set()
    try:
        for _, ns_pair in ET.iterparse(io.BytesIO(raw_bytes), events=("start-ns",)):
            prefix, uri = ns_pair
            if prefix == "xml" or re.fullmatch(r"ns\d+", prefix or ""):
                continue
            if prefix == "":
                default_ns = uri
            ET.register_namespace(prefix, uri)
            seen_uris.add(uri)
    except Exception:
        pass

    ET.register_namespace("", default_ns)
    if "http://www.google.com/kml/ext/2.2" not in seen_uris:
        ET.register_namespace("gx", "http://www.google.com/kml/ext/2.2")
    if "http://www.w3.org/2005/Atom" not in seen_uris:
        ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    return default_ns


def _find_main_kml_entry(zf: zipfile.ZipFile) -> str:
    kml_names = [
        n for n in zf.namelist()
        if not n.endswith("/") and n.lower().endswith(".kml")
    ]
    if not kml_names:
        raise ValueError("هیچ فایل KML داخل این KMZ پیدا نشد.")
    for name in kml_names:
        if name.lower() == "doc.kml":
            return name
    for name in kml_names:
        if Path(name).name.lower() == "doc.kml":
            return name
    kml_names.sort(key=lambda n: (n.count("/"), len(n)))
    return kml_names[0]


def _extract_owner_from_leaf(elem: ET.Element) -> Optional[str]:
    """استخراج نام مالک از نام آیتم، ExtendedData یا description (در صورت وجود)"""
    name = normalize_persian(child_text(elem, "name"))
    if name and PERSIAN_CHAR_RE.search(name) and name not in ("بدون نام", "سایر"):
        return name

    fields: Dict[str, str] = {}
    for sub in elem.iter():
        tag = strip_ns(sub.tag)
        if tag == "SimpleData":
            k = normalize_persian(sub.attrib.get("name", "")).lower()
            v = normalize_persian(sub.text or "")
            if k and v:
                fields[k] = v
        elif tag == "Data":
            k = normalize_persian(sub.attrib.get("name", "")).lower()
            v = normalize_persian(child_text(sub, "value"))
            if k and v:
                fields[k] = v

    if fields:
        full_keys = (
            "نام و نام خانوادگی", "نام کامل", "مالک", "نام مالک",
            "بهره بردار", "نام بهره بردار", "صاحب", "owner", "farmer", "full_name", "fullname",
        )
        for fk in full_keys:
            for k, v in fields.items():
                if fk in k and PERSIAN_CHAR_RE.search(v):
                    return v

        first_val = ""
        last_val = ""
        for k, v in fields.items():
            if not PERSIAN_CHAR_RE.search(v):
                continue
            if any(lk in k for lk in ("نام خانوادگی", "فامیلی", "شهرت", "family", "last")):
                last_val = v
            elif k in ("نام", "نام کوچک", "نام فرد", "first", "first_name", "fname"):
                first_val = v
        if first_val and last_val:
            return f"{first_val} {last_val}"
        if last_val:
            return last_val

    desc = child_text(elem, "description")
    if desc:
        plain = re.sub(r"<[^>]+>", "\n", desc)
        for line in plain.splitlines():
            clean_line = normalize_persian(line)
            match = re.match(
                r"^(?:نام\s*و\s*نام\s*خانوادگی|نام\s*مالک|مالک|بهره\s*بردار)\s*[:\-]\s*(.+)$",
                clean_line,
            )
            if match:
                candidate = match.group(1).strip()
                if PERSIAN_CHAR_RE.search(candidate):
                    return candidate

    return None


@dataclass
class FarmerGroup:
    full_name: str
    last_name: str
    letter: str
    items: List[ET.Element] = field(default_factory=list)

    @property
    def item_names(self) -> str:
        names = [child_text(el, "name") or "مورد" for el in self.items]
        return "، ".join(names[:5]) + (" ..." if len(names) > 5 else "")


class KmlVillageOrganizer:
    def __init__(self, file_path: str):
        self.file_path = Path(file_path)
        self.kml_entry_name: str = "doc.kml"
        self.namespace: str = "http://www.opengis.net/kml/2.2"
        self.has_ownership_folder: bool = False
        self.farmers: List[FarmerGroup] = []
        self.unclassified_items: List[ET.Element] = []
        self.letter_count: int = 0
        self.total_items: int = 0

        self._root: Optional[ET.Element] = None
        self._load()

    def _read_kml_bytes(self) -> bytes:
        suffix = self.file_path.suffix.lower()
        if suffix == ".kmz":
            with zipfile.ZipFile(self.file_path, "r") as zf:
                self.kml_entry_name = _find_main_kml_entry(zf)
                return zf.read(self.kml_entry_name)
        elif suffix == ".kml":
            return self.file_path.read_bytes()
        else:
            raise ValueError("فرمت فایل باید KMZ یا KML باشد.")

    def _find_ownership_folder_with_parent(
        self, node: ET.Element
    ) -> Tuple[Optional[ET.Element], Optional[ET.Element]]:
        for child in node:
            if strip_ns(child.tag) == "Folder":
                fname = child_text(child, "name")
                if is_ownership_folder_name(fname):
                    return node, child
                parent, nested = self._find_ownership_folder_with_parent(child)
                if nested is not None:
                    return parent, nested
        return None, None

    def _load(self):
        raw_bytes = _sanitize_kml_xml(self._read_kml_bytes())
        self.namespace = _register_namespaces(raw_bytes)
        self._root = ET.fromstring(raw_bytes)

        doc = None
        for child in self._root:
            if strip_ns(child.tag) == "Document":
                doc = child
                break
        if doc is None:
            doc = self._root

        placement_parent, ownership_folder = self._find_ownership_folder_with_parent(doc)
        self.has_ownership_folder = ownership_folder is not None

        existing_style_ids: Set[Tuple[str, str]] = set()
        for child in doc:
            tag = strip_ns(child.tag)
            if tag in STYLE_TAGS and child.attrib.get("id"):
                existing_style_ids.add((tag, child.attrib["id"]))

        hoisted_styles: List[ET.Element] = []
        farmer_map: Dict[str, List[ET.Element]] = {}
        unclassified: List[ET.Element] = []

        ownership_metadata: List[ET.Element] = []
        kept_children: List[ET.Element] = []
        ownership_idx = 0
        metadata_children: List[ET.Element] = []

        if ownership_folder is not None and placement_parent is not None:
            # ۱. بیرون کشیدن موارد از داخل پوشه حد مالکیت (و نگه‌داشتن متادیتای خود پوشه)
            for child in list(ownership_folder):
                tag = strip_ns(child.tag)
                if tag == "Folder":
                    self._collect_folder(
                        child, farmer_map, unclassified, existing_style_ids, hoisted_styles
                    )
                elif tag in LEAF_TAGS:
                    self._assign_leaf(child, farmer_map, unclassified)
                elif tag in STYLE_TAGS and child.attrib.get("id"):
                    key = (tag, child.attrib["id"])
                    if key not in existing_style_ids:
                        existing_style_ids.add(key)
                        hoisted_styles.append(copy.deepcopy(child))
                else:
                    ownership_metadata.append(copy.deepcopy(child))

            # ۲. جمع‌آوری پوشه‌های الفبایی قبلیِ کنار حد مالکیت برای جلوگیری از تکراری شدن
            for child in list(placement_parent):
                if child is ownership_folder:
                    ownership_idx = len(kept_children)
                    kept_children.append(child)
                elif strip_ns(child.tag) == "Folder":
                    fname = normalize_persian(child_text(child, "name"))
                    if is_alphabet_folder_name(fname) or fname == UNCLASSIFIED_FOLDER_NAME:
                        self._collect_folder(
                            child, farmer_map, unclassified, existing_style_ids, hoisted_styles
                        )
                    else:
                        kept_children.append(child)
                else:
                    kept_children.append(child)
        else:
            for child in list(doc):
                tag = strip_ns(child.tag)
                if tag == "Folder":
                    self._collect_folder(
                        child, farmer_map, unclassified, existing_style_ids, hoisted_styles
                    )
                elif tag in LEAF_TAGS:
                    self._assign_leaf(child, farmer_map, unclassified)
                else:
                    metadata_children.append(copy.deepcopy(child))

        # ۳. مرتب‌سازی کشاورزان بر اساس الفبای فارسی فامیلی
        groups: List[FarmerGroup] = []
        for full_name, items in farmer_map.items():
            if not items:
                continue
            last_name = extract_last_name(full_name)
            letter = get_letter_folder(last_name)
            if letter == UNCLASSIFIED_FOLDER_NAME:
                unclassified.extend(items)
                continue
            groups.append(
                FarmerGroup(
                    full_name=full_name,
                    last_name=last_name,
                    letter=letter,
                    items=items,
                )
            )

        groups.sort(
            key=lambda g: (persian_sort_key(g.last_name), persian_sort_key(g.full_name))
        )
        self.farmers = groups
        self.unclassified_items = unclassified

        by_letter: Dict[str, List[FarmerGroup]] = {}
        for farmer in self.farmers:
            by_letter.setdefault(farmer.letter, []).append(farmer)
        self.letter_count = len(by_letter)
        self.total_items = sum(len(f.items) for f in self.farmers) + len(unclassified)

        # ۴. ساخت پوشه‌های حروف الفبا و پوشه مجزای هر کشاورز داخل آن
        ns = self.namespace
        new_letter_folders: List[ET.Element] = []

        for letter in PERSIAN_ALPHABET:
            if letter not in by_letter:
                continue
            letter_folder = ET.Element(f"{{{ns}}}Folder")
            lf_name = ET.SubElement(letter_folder, f"{{{ns}}}name")
            lf_name.text = letter

            for farmer in by_letter[letter]:
                farmer_folder = ET.SubElement(letter_folder, f"{{{ns}}}Folder")
                ff_name = ET.SubElement(farmer_folder, f"{{{ns}}}name")
                ff_name.text = farmer.full_name

                for item in farmer.items:
                    farmer_folder.append(item)

            new_letter_folders.append(letter_folder)

        if self.unclassified_items:
            other_folder = ET.Element(f"{{{ns}}}Folder")
            of_name = ET.SubElement(other_folder, f"{{{ns}}}name")
            of_name.text = UNCLASSIFIED_FOLDER_NAME
            for item in self.unclassified_items:
                other_folder.append(item)
            new_letter_folders.append(other_folder)

        # ۵. قرار دادن پوشه‌های جدید کنار حد مالکیت (و نگه‌داشتن حد مالکیت سر جایش)
        if ownership_folder is not None and placement_parent is not None:
            for child in list(ownership_folder):
                ownership_folder.remove(child)
            for meta in ownership_metadata:
                ownership_folder.append(meta)

            for child in list(placement_parent):
                placement_parent.remove(child)
            for child in kept_children[: ownership_idx + 1]:
                placement_parent.append(child)
            for lf in new_letter_folders:
                placement_parent.append(lf)
            for child in kept_children[ownership_idx + 1 :]:
                placement_parent.append(child)

            _insert_styles_into_doc(doc, hoisted_styles)
        else:
            for child in list(doc):
                doc.remove(child)
            for meta in metadata_children:
                doc.append(meta)
            for style_el in hoisted_styles:
                doc.append(style_el)
            for lf in new_letter_folders:
                doc.append(lf)

        # ۶. تغییر رنگ خط مرز زمین‌ها به قرمز و ضخامت به ۲
        target_items: List[ET.Element] = []
        for farmer in self.farmers:
            target_items.extend(farmer.items)
        target_items.extend(self.unclassified_items)

        new_red_styles = _apply_parcel_boundary_styles(doc, target_items, ns)
        _insert_styles_into_doc(doc, new_red_styles)

    def _collect_folder(
        self,
        folder: ET.Element,
        farmer_map: Dict[str, List[ET.Element]],
        unclassified: List[ET.Element],
        existing_style_ids: Set[Tuple[str, str]],
        hoisted_styles: List[ET.Element],
    ):
        fname = normalize_persian(child_text(folder, "name"))
        sub_folders: List[ET.Element] = []
        leaf_items: List[ET.Element] = []

        for child in folder:
            tag = strip_ns(child.tag)
            if tag == "Folder":
                sub_folders.append(child)
            elif tag in LEAF_TAGS:
                leaf_items.append(child)
            elif tag in STYLE_TAGS and child.attrib.get("id"):
                key = (tag, child.attrib["id"])
                if key not in existing_style_ids:
                    existing_style_ids.add(key)
                    hoisted_styles.append(copy.deepcopy(child))

        if sub_folders:
            for sub in sub_folders:
                self._collect_folder(
                    sub, farmer_map, unclassified, existing_style_ids, hoisted_styles
                )
            for leaf in leaf_items:
                self._assign_leaf(leaf, farmer_map, unclassified)
            return

        if not leaf_items:
            return

        is_farmer_folder = (
            bool(fname)
            and bool(PERSIAN_CHAR_RE.search(fname))
            and not is_alphabet_folder_name(fname)
            and not is_ownership_folder_name(fname)
            and fname not in ("سایر", UNCLASSIFIED_FOLDER_NAME)
        )

        if is_farmer_folder:
            farmer_map.setdefault(fname, []).extend(copy.deepcopy(el) for el in leaf_items)
        else:
            for leaf in leaf_items:
                self._assign_leaf(leaf, farmer_map, unclassified)

    def _assign_leaf(
        self,
        elem: ET.Element,
        farmer_map: Dict[str, List[ET.Element]],
        unclassified: List[ET.Element],
    ):
        owner = _extract_owner_from_leaf(elem)
        if owner:
            farmer_map.setdefault(owner, []).append(copy.deepcopy(elem))
        else:
            unclassified.append(copy.deepcopy(elem))

    def build_organized_kml_bytes(self) -> bytes:
        if self._root is None:
            raise RuntimeError("فایل بارگذاری نشده است.")
        return ET.tostring(self._root, encoding="utf-8", xml_declaration=True)

    def save_organized(self, output_path: Path) -> Path:
        """ذخیره فایل مرتب‌شده با حفظ کامل تمام فایل‌های جانبی داخل KMZ"""
        target_path = Path(output_path)
        new_kml_bytes = self.build_organized_kml_bytes()

        if target_path.suffix.lower() == ".kmz":
            other_files: Dict[str, bytes] = {}
            kml_entry = "doc.kml"

            if self.file_path.suffix.lower() == ".kmz" and self.file_path.exists():
                kml_entry = self.kml_entry_name
                with zipfile.ZipFile(self.file_path, "r") as zin:
                    for item in zin.infolist():
                        if item.filename != self.kml_entry_name:
                            other_files[item.filename] = zin.read(item.filename)

            target_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(suffix=".kmz", dir=str(target_path.parent))
            os.close(fd)
            try:
                with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                    zout.writestr(kml_entry, new_kml_bytes)
                    for fname, data in other_files.items():
                        zout.writestr(fname, data)
                os.replace(tmp_name, target_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.remove(tmp_name)
                raise
        else:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(new_kml_bytes)

        return target_path