# Paquetes temporales de lectura para TestFlight

El cliente iOS de biq-onboard recibe un paquete temporal de JWT. Cada JWT autoriza un único GET exacto de App Store Connect, con ruta y consulta, y vence a los 15 minutos. El paquete sólo sirve para su entorno, ficha y grupo privado. La clave permanece en el Mac autorizado. Apple verifica las firmas.

## Preparación en el Mac

Usar un checkout del mismo commit que ejecutará el workflow, Python 3.12 con `httpx` y `PyJWT[crypto]` instalados en un entorno local aislado, una credencial ASC nueva y autorizada en la custodia local y el roster privado verificado. Desde la raíz de biq-onboard, este comando comprueba el roster y las consultas reales, pero se limita a mostrar el entorno, el build, el recuento y la hora de caducidad:

```sh
PYTHONPATH=scripts python -m mobile_tester_invites.generate_asc_tokens \
  --asc-config /ruta/privada/asc/signing.json \
  --environment staging --roster /ruta/privada/staging.roster.json \
  --selection owner --version '0.1.5 (9)'
```

En la carpeta privada del Mac, guarda `signing.json` con `issuer_id`, `key_id` y `private_key_file` (nombre del fichero `.p8` junto al JSON). La carpeta y los ficheros deben pertenecer al operador y estar restringidos a éste. Se aceptan, por ejemplo, 0700 para la carpeta y 0600 para los ficheros. El generador rechaza rutas de un repositorio Git, enlaces simbólicos en los ficheros de custodia y el ID retirado de la clave publicada anteriormente.

El operador autorizado puede añadir una versión a un secreto **existente** pasando `--publish --project <proyecto-autorizado>`. La referencia de GitHub apunta al secreto global con replicación configurada por Mobile. El programa selecciona `BIQ_ONBOARD_INVITES_STAGING_ASC` o `BIQ_ONBOARD_INVITES_PRO_ASC` según el entorno. Pasa el JSON por stdin a gcloud y muestra sólo el número de versión confirmado. No crea el secreto ni concede IAM. Si la carga acaba con un resultado incierto, consultar el inventario de versiones antes de repetir. No redirigir las trazas de depuración de HTTP o de gcloud a logs compartidos. [Añadir una versión](https://cloud.google.com/secret-manager/docs/add-secret-version).

Para el preview, usar la versión numérica recién creada y mantener iguales el entorno, la versión y los destinatarios. Generar el paquete inmediatamente antes de usarlo, teniendo en cuenta la espera del runner. Si Apple cambia la compilación, devuelve una página nueva o el paquete caduca durante el proceso, el cliente interrumpe la operación. Revalidar y emitir otro paquete. Si el envío se autoriza más tarde, el mismo procedimiento admite una versión nueva con los mismos destinos, sin reutilizar el JWT caducado. [Scopes de Apple](https://developer.apple.com/documentation/appstoreconnectapi/generating-tokens-for-api-requests).

## Integración

Leer el JSON del secreto numerado y llamar a `asc_auth.scoped_asc_client(bundle, environment=environment, target=target)` con el mismo `TestFlightTarget` del resolver. El CLI preserva la fase `asc` y el código HTTP disponible tanto al abrir el cliente como durante la resolución. Los códigos de paquete inválido, destino denegado y expiración son seguros para logs. La salida de operación no debe contener el paquete. El generador reutiliza el adaptador y captura sólo las peticiones realizadas. Las consultas de detalle requieren un build encontrado en el grupo verificado y el cliente valida el método y destino antes de adjuntar el JWT.
