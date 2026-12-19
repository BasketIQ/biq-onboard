# Invitaciones manuales de testers de Chispa&Hoop

El workflow **Mobile tester invitations** envía acceso a pruebas de tienda ya disponibles. La variante de aplicación se elige con `environment` (`staging` por defecto o `pro`). El estado de la release, la pertenencia al canal y la autorización del envío se verifican por separado.

## Preparación privada de destinatarios

Mantén en custodia los CSV de las listas realmente asignadas a Internal testing de Play y al grupo privado de TestFlight del entorno. Usa una exportación de consola si la vista la ofrece. Si sólo ofrece la lista visible, prepara el CSV desde esa lista y verifica su recuento en consola. Incluye únicamente cuentas con acceso vigente. Conserva los CSV para renovar la verificación sin volver a etiquetar todos los destinatarios. Reconcilia altas y bajas antes de reutilizarlos.

El importador acepta CSV UTF-8 con cabecera `email,locale,sets`. `locale` es opcional, con `es-ES` como valor inicial si ninguna plataforma indica idioma. En `sets` se pueden poner nombres como `pilot staff` separados por espacios. Si el mismo correo autorizado figura en dos tiendas, las etiquetas se unen y se conserva una sola cuenta. Un conflicto de idioma o un duplicado en un CSV necesita corrección de la fuente. Usa únicamente identificadores de subconjunto sin datos personales.

Acompaña los CSV de un JSON privado de observación de canales. Para Android, declara el `versionCode` instalable como texto y añade `name` si la etiqueta visible y la respuesta Play permiten acreditar el nombre de versión. Ejemplo sintético

```json
{"android": {"version": "7", "name": "0.1.5"}, "ios": {"app_id": "123", "group_id": "private-group"}}
```

Ejecuta el importador en un directorio privado fuera de los checkouts. Verifica los miembros y el build inmediatamente antes de importar y registra la hora RFC 3339 de la comprobación. El workflow rechaza una verificación de más de 12 horas.

```sh
PYTHONPATH=scripts python -m mobile_tester_invites.import_roster \
  --environment staging --verified-at 2026-01-02T10:00:00Z \
  --android /private/qa/android.csv --ios /private/qa/ios.csv \
  --channels /private/qa/channels.json --out /private/qa/roster.json
```

El ejemplo usa una fecha ficticia. Omite la plataforma que no esté incluida. En iOS, usa el ID de la ficha y el ID del grupo interno privado del entorno. El adaptador coteja el bundle, el grupo, los testers por correo y los builds disponibles. El correo abre las instrucciones de TestFlight y recuerda aceptar la invitación original de Apple. [Pruebas internas de Apple](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/)

Para recordar una beta externa privada ya aceptada, añade `"external": true` a `channels.ios` y usa el ID del grupo externo. Se exige estado ACCEPTED o INSTALLED y build disponible en pruebas externas. El botón abre la ficha de TestFlight. No se envían invitaciones de Apple.

El importador escribe el resultado con permisos 0600 y muestra el recuento. El responsable de la lista carga el manifiesto en el Secret Manager del entorno y fija su versión numérica en ambos entornos de GitHub correspondientes. Usa el intervalo de verificación para detectar cambios entre el preview y el envío. El manifiesto de Play es necesario porque la API de testers expone direcciones de Google Groups y la pista actual usa una lista nominal de Console. [Play Testers API](https://developers.google.com/android-publisher/api-ref/rest/v3/edits.testers).

## Preview y envío

1. Ejecuta `preview` desde main. Elige `auto`, `android` o `ios` y `all` o un subconjunto del fichero privado. Con `auto` cada cuenta recibe como máximo un mensaje, con botones para las plataformas que le corresponden. Los resúmenes sólo muestran recuentos, versiones y un código de aprobación.
2. Deja vacías las versiones para resolver la última instalable. Si se indica un `android_version`, usa el `versionCode`. El opt-in de Google Play abre la pista, por lo que un número anterior sólo visible en el historial no puede seleccionarse con ese enlace. En iOS, la entrada explícita usa el formato completo `0.1.5 (8)`. Si hay varias builds instalables, se ordenan numéricamente por versión de marketing y número de compilación. El estado PUBLISHED de la API se coteja con el build disponible para testers observado en Console porque la API puede incluir releases detenidas. [Play ReleaseSummary](https://developers.google.com/android-publisher/api-ref/rest/v3/applications.tracks.releases). La consulta usa GET de releases con `qa`, el identificador de pruebas internas documentado por Play. Sólo ante HTTP 404 prueba `internal` como alias de compatibilidad para el mismo paquete. Un doble 404 emite `play_internal_track_not_found`. La respuesta debe identificar la pista consultada mediante el nombre corto o el recurso exacto `applications/{package}/tracks/{track}`. [API de releases](https://developers.google.com/android-publisher/api-ref/rest/v3/applications.tracks.releases/list) · [Identificadores de pista](https://developers.google.com/android-publisher/tracks).
3. Revisa los recuentos y perfiles. Si procede la distribución, selecciona `send` con las mismas entradas y pega el código del preview. El workflow vuelve a resolver el plan. Si cambia el conjunto, las versiones, el contenido, el remitente, el commit o la campaña, genera un preview nuevo.
4. Si necesitas un recordatorio deliberado de la misma versión, usa un ID de `campaign` nuevo y vuelve a preparar el preview. Para reintentar un envío, conserva el ID. Sin ID se deduplica por cuenta, entorno y combinación de builds. Con ID se deduplica por cuenta y campaña en el entorno. Usa etiquetas opacas sin direcciones ni nombres.

El recibo guarda identificadores derivados por HMAC, sin destinatario ni cuerpo. Ante un fallo parcial, repite preview y envío con los mismos datos, campaña y remitente. El registro persistente omite lo ya confirmado. Para un intento cuyo resultado es incierto, el mismo payload y la misma clave de Resend permiten reintentar hasta 22 horas desde la primera reserva. Después, verifica el resultado en Resend con el operador autorizado antes de decidir una recuperación. Un ID diferente representa un nuevo envío. No lo uses para recuperar un lote de estado incierto. [Idempotencia de Resend](https://resend.com/changelog/idempotency-keys).

## Correo y ejecución en Onboard

El workflow se mantiene en `BasketIQ/biq-onboard`. Su paquete de operación en `scripts/mobile_tester_invites` porta el layout, el logo CID y el transporte Resend del correo de acceso de App. El cliente de invitaciones a clubes de Onboard sigue llamando a App para el correo de clubes. Cada botón incluye su PNG local de 22 px como adjunto CID. El correo sólo adjunta los iconos de las plataformas incluidas, además del logo del encabezado. La imagen de Google Play procede del icono de su web y conserva el arte original. [Origen del icono de Google Play](https://www.gstatic.com/android/market_images/web/favicon_v3.ico) Mantén sincronizada la identidad visual de este paquete cuando cambie el correo de acceso.

## Puesta en servicio

El único job, `invitations`, exige `self-hosted`, `macOS`, `ARM64` y `development`. Si ese pool local no tiene capacidad, el job queda en cola. Instala dependencias en un entorno Python temporal del job y lo limpia al finalizar, también en caso de fallo. El workflow se ejecuta sólo desde main y el modo inicial sigue siendo preview.

- Registra identidad, variables y recursos en `biq-app-cfg`. Crea entornos de GitHub `mobile-invites-{staging,pro}-{preview,send}` restringidos a main, y usa los controles habituales de autorización del repositorio para `send`.
- Configura `GCP_BIQ_WIF_PROVIDER` y `BIQ_TESTER_INVITES_SA` con identidades distintas para preview y envío. Ambas leen únicamente sus versiones de `BIQ_TESTER_INVITES_ROSTER_SECRET` y `BIQ_TESTER_INVITES_HMAC_SECRET`, mediante referencias `projects/.../secrets/.../versions/N`. Scope de Play Android Publisher e identidad de Play con acceso de lectura a releases de los paquetes nuevos. Prueba primero que el GET de releases funciona con ese acceso. Para iOS, fija `BIQ_TESTER_INVITES_ASC_SECRET` con una referencia numerada al paquete del entorno. El runner recibe únicamente JWT efímeros para GET concretos, con vigencia de 15 minutos. El operador los firma en el Mac, donde permanece la clave de App Store Connect. [Preparación de tokens ASC](mobile-tester-invitations-asc.md)
- Configura `BIQ_TESTER_INVITES_SENDER` con el mismo remitente de acceso aprobado en los dos modos. Sólo la identidad de envío debe leer `BIQ_TESTER_INVITES_RESEND_SECRET` y tener permisos de lectura y creación de objetos en el prefijo del entorno de `BIQ_TESTER_INVITES_LEDGER_BUCKET`. Usa un bucket privado sin permiso de borrar para el workflow. Conserva los recibos y la clave HMAC para preservar la deduplicación. La rotación de esa clave requiere un plan de migración del registro.
- Verifica primero un preview con miembros y builds atestiguados. Tras la autorización operativa, usa un subconjunto pequeño para la primera distribución y verifica recepción, acceso al canal privado e instalación con cuenta habilitada. La implementación sólo se verifica con transporte simulado.

## Diagnóstico de una ejecución

El paso del CLI emite un objeto `tester_invitations_stopped` con fase, motivo fijo y código HTTP cuando lo facilita el cliente. `wif` incluye fallos al cargar o refrescar credenciales de Google. `secret_manager` distingue el cometido del secreto (lista, aprobación, ASC o proveedor). `play` y `asc` distinguen la comprobación de cada tienda. `ledger.setup`, `ledger.reserve` y `ledger.complete` indican en qué operación falló el registro del envío. Los fallos devueltos por el proveedor de correo se agrupan por motivo y estado HTTP. El resultado conserva los recuentos de envíos pendientes y las reglas de reintento.

Estos campos permiten decidir si se debe revisar WIF, permisos, configuración o el estado de la tienda. Las URLs, cuerpos, nombres de recursos y datos de destinatarios quedan fuera de los diagnósticos.

### Android PRO · Alpha

Para la prueba cerrada, verifica en Play Console la lista asignada a Alpha y la versión disponible para testers seleccionados. Usa exclusivamente las cuentas habilitadas que coincidan con el censo vigente. En el manifiesto privado, configura `channels.android.track` con `alpha`, `version` con el código verificado como texto y `name` con la versión de la app. Etiqueta las filas destinatarias con el conjunto `pro_android_alpha`. Un fichero de altas pendientes no acredita acceso a Play.

Selecciona `pro`, `android`, `pro_android_alpha` y una campaña exclusiva de esta invitación en modo `preview`. Comprueba recuento y versión. Alpha solo consulta la pista `alpha`. La selección específica y la pista se exigen mutuamente. La invitación incluye el enlace de adhesión a la cerrada seguido de la ficha de instalación. Para repetir esta campaña conserva el mismo identificador. Los testers que aceptaron la prueba interna deben salir de ella antes de participar en Alpha.

### Android PRO · Closed testing

Verify the selected Alpha list and available release in Play Console. Only include enabled addresses matching the current register. Use `channels.android.track=alpha`, a string version code, the verified version name and the `pro_android_alpha` recipient set. Run preview with `pro`, `android`, that exact selection and a distinct campaign ID. Check the recipient count and release. Keep the same campaign ID for retries. Internal testers must leave the internal test before joining Alpha. The Alpha resolver never falls back to internal testing.

### Guía previa de iPhone / iPhone setup guide

Para enviar únicamente la guía previa, usar PRO, iOS y la selección privada `pro_ios_guide`. El censo de Reporting debe tener el mismo valor en `purpose`, filas exclusivas de iOS y `channels={"ios":{"guide_only":true}}`. Dejar las versiones vacías. La guía incluye el icono y la descarga de TestFlight. No invoca App Store Connect. Previsualizar antes de enviar y mantener el mismo identificador de campaña en reintentos.

The PRO iOS guide requires the same explicit selection and private roster purpose, iOS-only rows, guide-only channel and empty build inputs. It sends setup instructions before enrollment, without accessing Apple or assigning builds. Preview before sending and reuse the campaign ID for retries.
