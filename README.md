# BuscadorMusicXML_Movil

Busca partituras MusicXML (`.mxl`, `.musicxml`, `.xml`) por nombre y las guarda en
la carpeta Descargas del teléfono. Funciona con Termux y el navegador.

## Instalación (una sola vez)

1. Instala **Termux** desde F-Droid (https://f-droid.org/packages/com.termux/).
2. Deja `BuscadorMusicXML_Movil.zip` en la carpeta Descargas del teléfono.
3. Abre Termux y escribe, línea por línea:

```
pkg update
pkg install python
termux-setup-storage
```

   Android preguntará si permites el acceso a los archivos: toca **Permitir**.

4. Descomprime el proyecto:

```
cd ~
python -m zipfile -e ~/storage/downloads/BuscadorMusicXML_Movil.zip .
```

## Uso diario

```
cd ~/BuscadorMusicXML_Movil
bash start.sh
```

Se abre el navegador; si no, entra a http://127.0.0.1:8765
Para apagarlo: `bash start.sh detener`

La primera búsqueda necesita internet y tarda más, porque prepara el índice de las
colecciones. Después, buscar en ese índice funciona sin internet (descargar, no).

Si Android cierra Termux solo, pon su batería en "Sin restricciones" en Ajustes.

## Token de GitHub (opcional)

Sin token ya busca en 9 colecciones y en la lista de repositorios. Con token busca
además archivos `.musicxml` y `.xml` en el código público de GitHub.

Créalo en GitHub: Settings > Developer settings > Fine-grained tokens, con acceso
"Public repositories" y sin ningún permiso extra. Luego, en Termux:

```
read -rs T && (umask 077; echo "$T" > ~/.github_token); unset T
bash start.sh detener
bash start.sh
```

Al escribir la primera línea, pega el token y pulsa Enter (no se ve en pantalla).

## Dónde quedan los archivos

- Con permiso: `~/storage/downloads`, que es la carpeta Descargas. Siguen ahí aunque
  desinstales Termux.
- Sin permiso: en `descargas/`, dentro del proyecto, y además los entrega el navegador.
- Nunca se sobrescribe: si el nombre existe con otro contenido, se guarda como `(2)`.

## Limitaciones y alternativa limpia

| No se puede automatizar | Qué hacer |
|---|---|
| MuseScore, Musicalion: cuenta, pago o API privada | Descargar en su web con tu cuenta |
| CAPTCHA o bloqueo (CPDL usa Cloudflare) | Tocar "Buscar en el sitio" y seguir a mano |
| IMSLP y CPDL: aquí solo dan fichas | Tocar "Abrir página" y descargar allí |
| Buscar archivos `.mxl` en todo GitHub: no los indexa | Abrir un REPO y tocar "Ver partituras" |
| Límite de GitHub sin token: 60 consultas por hora | Esperar o usar el token |
| Archivos guardados con Git LFS | Abrirlos en GitHub |

Que un archivo sea público no significa que sea libre: revisa su licencia en
"Vista previa > Ver en GitHub".

## Seguridad

El servidor solo escucha en 127.0.0.1, solo descarga de `raw.githubusercontent.com`,
comprueba que el archivo sea una partitura, limpia el nombre y admite hasta 25 MB.
El token solo se envía a `api.github.com`.

## Convertirlo en APK (opcional)

Lo más simple es Chrome > menú > "Agregar a pantalla principal".

Para un APK, crea en Android Studio una actividad con un `WebView` que cargue
`http://127.0.0.1:8765`, y ten en cuenta:

- Permiso `INTERNET` y `network_security_config` con `cleartextTrafficPermitted="true"`
  solo para `127.0.0.1`.
- `settings.javaScriptEnabled = true`.
- En `shouldOverrideUrlLoading`, abre los enlaces externos con `Intent.ACTION_VIEW`.
- Termux debe seguir encendido: el APK sería solo la pantalla. Para no depender de
  Termux hay que incluir Python en el APK (por ejemplo, con Chaquopy).
- Da a Termux el permiso de archivos: el respaldo por navegador no funciona en WebView.
