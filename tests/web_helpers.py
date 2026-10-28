from html.parser import HTMLParser


class FormFields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and values.get("name"):
            self.fields.setdefault(values["name"], values.get("value", ""))


def form_fields(response):
    parser = FormFields()
    parser.feed(response.text)
    return parser.fields


async def login(client, username="buyer"):
    page = await client.get("/login")
    response = await client.post(
        "/login",
        data={
            "username": username,
            "password": "demo-password",
            "csrf": form_fields(page)["csrf"],
        },
    )
    assert response.status_code == 303
    return response
