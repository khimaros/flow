LXML_MISSING = (
    "XmlSelect needs the lxml package: install it into the interpreter flow "
    "runs (e.g. `pip install lxml`, or `uv pip install --python \"$(mise which "
    "python)\" lxml`)"
)


def spec():
    return {
        "name": "XmlSelect",
        "title": "XML Select",
        "category": "Data",
        "description": "Select nodes from XML or HTML content using an XPath expression",
        "inputs": [
            {
                "name": "input",
                "type": "string",
                "ui": "textarea",
                "required": True,
                "description": "XML or HTML content to query",
            },
            {
                "name": "query",
                "type": "string",
                "required": True,
                "description": "XPath expression (e.g. '//div[@class=\"comment\"]')",
            },
            {
                "name": "strict",
                "type": "boolean",
                "ui": "checkbox",
                "default": False,
                "description": "strict XML parsing (when off, uses lenient HTML parsing)",
            },
        ],
        "outputs": [
            {
                "name": "matches",
                "type": "list",
                "description": "list of text content from matching nodes",
            },
            {
                "name": "count",
                "type": "integer",
                "description": "number of matches found",
            },
        ],
    }


def execute(inputs):
    content = inputs.get("input", "")
    query = inputs.get("query", "")
    strict = inputs.get("strict", False)

    if not content or not query:
        return {"matches": [], "count": 0}

    # imported here, not at module scope: a top-level import of a package that
    # is not installed fails the whole node load, so the node vanishes from the
    # registry instead of saying what is wrong. meshtastic_send does the same.
    try:
        from lxml import etree, html
    except ImportError as e:
        raise RuntimeError(LXML_MISSING) from e

    if strict:
        doc = etree.fromstring(content.encode("utf-8"))
    else:
        doc = html.fromstring(content)

    nodes = doc.xpath(query)

    matches = []
    for node in nodes:
        if isinstance(node, str):
            matches.append(node)
        elif hasattr(node, "text_content"):
            matches.append(node.text_content().strip())
        else:
            matches.append(str(node))

    return {"matches": matches, "count": len(matches)}
