"""Tester copy rendered with the Chispa&Hoop transactional email layout."""

from html import escape

from .locales import normalize_locale

# Visual layout, button style and CID shared with the App sign-in email.

BRAND_IMAGE_ID = "chispa-mail-v1"
BRAND_IMAGE_SRC = f'<img src="cid:{BRAND_IMAGE_ID}"'
_STORE_ICONS = {"android": "google-play-v1", "ios": "apple-ios-v1"}
INLINE_IMAGES = {
    BRAND_IMAGE_ID: f"{BRAND_IMAGE_ID}.png",
    _STORE_ICONS["android"]: "google-play.png",
    _STORE_ICONS["ios"]: "apple-ios.png",
}
_ICON_STYLE = "display:inline-block;vertical-align:middle;border:0;margin-right:8px;"
_BUTTON_STYLE = (
    "display:inline-block;padding:13px 12px;background-color:#ff8a3d;color:#102038;"
    "border-radius:8px;font-size:15px;font-weight:bold;text-decoration:none;white-space:nowrap;"
)

MAIL_COPY = {
    "es-ES": {
        "android-alpha": (
            "Chispa&Hoop · Tu invitación para Android",
            "<p>Abre este correo en tu Android. En Chrome y en Play Store, elige la cuenta de Google "
            "que nos diste para la beta.</p>"
            "<p><strong>1. Únete a la prueba</strong><br>"
            "Pulsa el botón y acepta participar en Google Play. Este paso te da acceso a la beta. "
            "No hace falta esperar otro correo de Google.</p>"
            '<p><a href="{join}">Unirme a la prueba</a></p>'
            "<p><strong>2. Instala Chispa&amp;Hoop</strong><br>"
            "Cuando Google confirme que ya eres tester, vuelve a este correo, abre la ficha y pulsa "
            "<strong>Instalar</strong>.</p>"
            '<p><a href="{install}">Instalar desde Google Play</a></p>'
            "<p><strong>¿Aparece «Elemento no encontrado»?</strong><br>"
            "Comprueba la cuenta activa en Play Store. Espera unos minutos y abre de nuevo el segundo "
            "enlace en Chrome. Si sigue fallando, responde al WhatsApp de bienvenida.</p>"
            "<p>Regístrate con el correo que nos diste para la beta. En el correo de la "
            "<strong>Jornada 1</strong> encontrarás los primeros pasos.</p>",
        ),
        "mobile-test": (
            "Tu invitación para probar Chispa&Hoop · {environment}",
            '<p>Ya puedes instalar Chispa&amp;Hoop desde la tienda y probar el entorno {environment}.</p>'
            '<p>Abre el enlace en tu móvil con la cuenta autorizada para la prueba.</p>',
        ),
    },
    "en": {
        "android-alpha": (
            "Chispa&Hoop · Your Android invitation",
            "<p>Open this email on Android. In Chrome and the Play Store, select the Google Account "
            "you gave us for the beta.</p>"
            "<p><strong>1. Join the test</strong><br>Tap the button and accept the invitation on Google Play. "
            "This gives you access to the beta. You don’t need to wait for an email from Google.</p>"
            '<p><a href="{join}">Join the test</a></p>'
            "<p><strong>2. Install Chispa&amp;Hoop</strong><br>Once Google confirms you’re a tester, "
            "come back to this email, open the listing and tap <strong>Install</strong>.</p>"
            '<p><a href="{install}">Install from Google Play</a></p>'
            "<p><strong>Seeing “Item not found”?</strong><br>Check the active account in the Play Store. "
            "Wait a few minutes and reopen the second link in Chrome. If it still fails, reply to "
            "our welcome message on WhatsApp.</p>"
            "<p>Sign up with the email you gave us for the beta. Your <strong>Day 1</strong> "
            "email will walk you through your first steps.</p>",
        ),
        "mobile-test": (
            "Your Chispa&Hoop test invitation · {environment}",
            '<p>You can now install Chispa&amp;Hoop from the store and try the {environment} environment.</p>'
            '<p>Open the link on your phone using your authorised test account.</p>',
        ),
    },
}


def render_email(
    kind: str, locale: str, *, branded: bool = True,
    buttons: tuple[tuple[str, str, str, str, str], ...] = (), note: str = "", **values: str,
) -> tuple[str, str]:
    language = normalize_locale(locale)
    subject_template, body = MAIL_COPY[language][kind]
    subject = subject_template.format(**values)
    if branded:
        body = body.replace("<p>", '<p style="margin:0 0 16px;">')
        if kind == "android-alpha":
            icon = f'<img src="cid:{_STORE_ICONS["android"]}" width="22" height="22" alt="" style="{_ICON_STYLE}">'
            for action in ("join", "install"):
                anchor = '<a href="{' + action + '}"'
                body = body.replace(anchor + '>', anchor + ' style="' + _BUTTON_STYLE + '">' + icon)
    content = body.format(**{key: escape(str(value), quote=True) for key, value in values.items()})
    if any(platform == "android" for platform, *_ in buttons):
        content = ""
    for platform, label, url, title, instruction in buttons:
        if title:
            content += f'<p style="margin:20px 0 4px;"><strong>{escape(title)}</strong></p>'
            content += f'<p style="margin:0 0 12px;">{escape(instruction)}</p>'
        style = f' style="{_BUTTON_STYLE}"' if branded else ""
        text = escape(label)
        if branded:
            icon = _STORE_ICONS[platform]
            text = (
                f'<img src="cid:{icon}" width="22" height="22" alt="" style="{_ICON_STYLE}">'
                f'<span style="vertical-align:middle;">{text}</span>'
            )
        content += f'<p><a href="{escape(url, quote=True)}"{style}>{text}</a></p>'
    if note:
        content += f'<p>{escape(note)}</p>'
    if not branded:
        return subject, f'<div lang="{language}">{content}</div>'
    return subject, f"""
<div lang="{language}">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background-color:#eef2f6;font-family:Arial,Helvetica,sans-serif;">
    <tr><td align="center" style="padding:18px 12px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="max-width:560px;border:1px solid #d9e2ec;font-family:Arial,Helvetica,sans-serif;">
        <tr><td bgcolor="#102038" style="padding:14px 20px;">
          <table role="presentation" cellpadding="0" cellspacing="0">
            <tr>
              <td style="padding-right:12px;">{BRAND_IMAGE_SRC} width="48" height="48" alt=""
                                                  style="display:block;border:0;"></td>
              <td style="color:#ffffff;font-size:20px;font-weight:bold;">Chispa&amp;Hoop</td>
            </tr>
          </table>
        </td></tr>
        <tr><td bgcolor="#ffffff" style="padding:23px 20px 9px;color:#14253b;font-size:16px;line-height:1.55;">
          <h1 style="margin:0 0 14px;font-size:25px;line-height:1.2;">{escape(subject)}</h1>
          {content}
        </td></tr>
        <tr><td bgcolor="#f7f9fb" style="padding:13px 20px;color:#4b5c70;font-size:13px;">
          <a href="mailto:info@chispahoop.com" style="color:#4b5c70;">info@chispahoop.com</a>
        </td></tr>
      </table>
    </td></tr>
  </table>
</div>
""".strip()
