"""Reading and writing Larian LSX (XML) resource files.

Game resources are cloned from the player's own game files and modified, so the
generated banks always use the attribute layout of the installed game version.
"""

import copy
import uuid
import xml.etree.ElementTree as ET

LSX_VERSION = {"major": "4", "minor": "7", "revision": "1", "build": "3"}


def new_uuid():
    return str(uuid.uuid4())


def parse(path):
    return ET.parse(path).getroot()


def attr(node, name, default=None):
    for a in node.findall("attribute"):
        if a.get("id") == name:
            return a.get("value")
    return default


def set_attr(node, name, value, type_="FixedString"):
    for a in node.findall("attribute"):
        if a.get("id") == name:
            a.set("value", str(value))
            return a
    a = ET.Element("attribute", {"id": name, "type": type_, "value": str(value)})
    # attributes come before the <children> element
    children = node.find("children")
    if children is not None:
        node.insert(list(node).index(children), a)
    else:
        node.append(a)
    return a


def children(node, node_id=None):
    c = node.find("children")
    if c is None:
        return []
    return [n for n in c.findall("node") if node_id is None or n.get("id") == node_id]


def ensure_children(node):
    c = node.find("children")
    if c is None:
        c = ET.SubElement(node, "children")
    return c


def remove_children(node, node_id):
    c = node.find("children")
    if c is None:
        return
    for n in list(c.findall("node")):
        if n.get("id") == node_id:
            c.remove(n)


def clone(node):
    return copy.deepcopy(node)


def regions(root):
    return {r.get("id"): r for r in root.findall("region")}


def bank_resources(root, region_id):
    """Resource nodes of a bank region such as VisualBank / MaterialBank."""
    reg = regions(root).get(region_id)
    if reg is None:
        return []
    out = []
    for bank in reg.findall("node"):
        out.extend(children(bank, "Resource"))
    return out


def iter_template_objects(root):
    reg = regions(root).get("Templates")
    if reg is None:
        return []
    out = []
    for top in reg.findall("node"):
        out.extend(children(top, "GameObjects"))
    return out


class Document:
    """An LSX document being built: a list of regions each holding one root node."""

    def __init__(self):
        self.root = ET.Element("save")
        ET.SubElement(self.root, "version", LSX_VERSION)

    def bank(self, region_id):
        for r in self.root.findall("region"):
            if r.get("id") == region_id:
                return r.find("node")
        reg = ET.SubElement(self.root, "region", {"id": region_id})
        return ET.SubElement(reg, "node", {"id": region_id})

    def add(self, region_id, node):
        ensure_children(self.bank(region_id)).append(node)

    def write(self, path):
        _indent(self.root)
        tree = ET.ElementTree(self.root)
        tree.write(path, encoding="utf-8", xml_declaration=True)


def _indent(elem, level=0):
    pad = "\n" + "    " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = pad + "    "
        for child in elem:
            _indent(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = pad
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = pad


def replace_entries(root, entries, region_id):
    """An LSX file like `root` (a game file, or None) holding only `entries`."""
    if root is None:
        root = ET.Element("save")
        ET.SubElement(root, "version", dict(LSX_VERSION))
        reg = ET.SubElement(root, "region", {"id": region_id})
        top = ET.SubElement(reg, "node", {"id": region_id})
        ET.SubElement(top, "children")
    else:
        root = copy.deepcopy(root)
    parent = None
    for p in root.iter():
        for c in list(p):
            if c.tag == "node" and attr(c, "SlotName") is not None and attr(c, "VisualResource") is not None:
                parent = parent if parent is not None else p
                p.remove(c)
    if parent is None:
        parent = root.find(".//region/node/children")
    for e in entries:
        parent.append(e)
    _indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode").encode("utf-8")


def make_node(node_id, attributes, kids=None):
    """attributes: list of (name, type, value)."""
    n = ET.Element("node", {"id": node_id})
    for name, type_, value in attributes:
        ET.SubElement(n, "attribute", {"id": name, "type": type_, "value": str(value)})
    if kids:
        c = ET.SubElement(n, "children")
        for k in kids:
            c.append(k)
    return n


def meta_lsx(folder, name, mod_uuid, description, author, dependencies=()):
    """meta.lsx for a mod. dependencies: list of (folder, name, uuid, version64)."""
    deps = [make_node("ModuleShortDesc", [
        ("Folder", "LSString", d[0]), ("MD5", "LSString", ""), ("Name", "LSString", d[1]),
        ("PublishHandle", "uint64", "0"), ("UUID", "guid", d[2]), ("Version64", "int64", d[3]),
    ]) for d in dependencies]
    version = str(1 << 55)
    info = make_node("ModuleInfo", [
        ("Author", "LSString", author), ("CharacterCreationLevelName", "FixedString", ""),
        ("Description", "LSString", description), ("Folder", "LSString", folder),
        ("LobbyLevelName", "FixedString", ""), ("MD5", "LSString", ""),
        ("MainMenuBackgroundVideo", "FixedString", ""), ("MenuLevelName", "FixedString", ""),
        ("Name", "LSString", name), ("NumPlayers", "uint8", "4"), ("PhotoBooth", "FixedString", ""),
        ("StartupLevelName", "FixedString", ""), ("Tags", "LSString", ""), ("Type", "FixedString", "Add-on"),
        ("UUID", "FixedString", mod_uuid), ("Version64", "int64", version),
    ], [
        make_node("PublishVersion", [("Version64", "int64", version)]),
        make_node("TargetModes", [], [make_node("Target", [("Object", "FixedString", "Story")])]),
    ])
    root = ET.Element("save")
    ET.SubElement(root, "version", {"major": "4", "minor": "0", "revision": "9", "build": "331"})
    reg = ET.SubElement(root, "region", {"id": "Config"})
    top = make_node("root", [], [make_node("Dependencies", [], deps) if deps else make_node("Dependencies", []), info])
    reg.append(top)
    _indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode").encode("utf-8")
