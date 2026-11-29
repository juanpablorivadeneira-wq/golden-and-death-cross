# Decisiones de diseño — Cross Monitor

Referencia viva: qué se decidió, por qué y qué se descartó. Los chats y los informes son el
historial; esto es lo vigente. Cada entrada lleva número; una decisión no se borra, se
reemplaza con otra que la cite.

## D1 · Sistema personal, de un solo usuario, independiente de BuildKontrol (2026-11-28)
Cross Monitor es de uso personal y nunca se mezcla con BuildKontrol. De la forma de trabajar
de Jimmy se toma lo que da estabilidad (migraciones numeradas, reglas comprobadas por
pruebas, capas separadas, decisiones escritas, respaldos) y se descarta lo que no paga a
esta escala: PostgreSQL, multiempresa, módulos con ventanilla formal, informe para Jimmy.

## D2 · El esquema de la base son migraciones numeradas, nunca editadas (2026-11-28)
`backend/app/migraciones/V00N__nombre.sql`, aplicadas en orden al arrancar, cada una dentro
de una transacción (entra completa o no entra) y anotada en `schema_version` con la huella
de su contenido. Una migración aplicada no se edita: un cambio nuevo es un archivo nuevo; si
una aplicada cambia en disco, la app se niega a arrancar. La huella ignora la diferencia
CRLF/LF para que el mismo archivo valga en Windows y en Docker. `V001` adopta sin tocar los
datos las bases creadas cuando el esquema vivía dentro de `db.py`. Antes de migrar una base
que ya tiene datos se saca una copia (`…-antes-de-V00N.db`); si no se puede copiar, no se migra.

## D3 · SQLite, un solo archivo (2026-11-28)
Un usuario, pocas tablas: el mismo archivo sirve en la PC y dentro de Docker en el Synology
sin cambiar código, y respaldarlo es copiar un archivo. PostgreSQL obligaría a tener Docker
encendido en la PC para el uso diario. Se revisa solo si algún día hay más de un usuario.

## D4 · Dónde vive la base y cómo se respalda (2026-11-28)
En la PC la base vive en `%LOCALAPPDATA%\CrossMonitor\monitor.db` (lanzador local y `.exe`
usan la misma), **fuera** de la carpeta del proyecto: esa carpeta la sincroniza Synology
Drive y una base SQLite abierta no debe sincronizarse archivo por archivo. Lo que sí va a la
carpeta sincronizada son los respaldos (`data/respaldos/monitor-AAAA-MM-DD.db`): uno por día,
refrescado al arrancar y después de cada escaneo. Se conservan solo los 2 últimos días
(`BACKUP_DIR`, `BACKUP_KEEP`) y la copia previa a la última migración: son para volver atrás
tras un daño reciente, no un archivo histórico. Lo que se pueda volver a bajar de Yahoo
(precios, fundamentales) no debe entrar en el respaldo.
En Docker la base vive en el volumen `/data`; al desplegar en el Synology, `BACKUP_DIR` debe
apuntar a una carpeta del NAS que entre en Hyper Backup. Cuando el sistema esté en el
Synology, esa base será la única real y la PC queda para desarrollo.

## D5 · Tres capas, comprobadas por una prueba (2026-11-28)
**Datos** (`db.py`, `migraciones/`, `respaldo.py`): lo único que habla con SQLite, y no
depende de quien lo usa. **Cálculo** (`engine`, `technical`, `radar200`,
`fundamental_research`): funciones puras, sin base ni Internet, que se prueban con datos
fijos. **Rutas** (`routers/`): solo HTTP; las monta únicamente `main.py`.
`tests/test_arquitectura.py` lo hace cumplir leyendo los `import`. Pendiente: partir
`routers/quotes.py` por pestaña y sacar las llamadas a Yahoo de `fundamentals.py` y
`trullas.py` para que su cálculo también quede puro.

## D6 · Sin verde no hay commit (2026-11-28)
"git" significa: revisión de código de los cambios, todas las pruebas (`pytest` en
`backend/`, `node --test tests/*.test.cjs` en `frontend/`), commit y push. Cada bug que se arregla deja
una prueba que lo habría detectado.

## D7 · La barra del menú es probabilidad de cruce, no de ganancia (2026-11-28)
`cross_prob` es la probabilidad histórica de que el cruce pendiente ocurra en 20 sesiones,
calibrada fuera de muestra para medias 50/200 (EMA y SMA) con 63 tickers. Anticipa el cruce;
el mismo estudio midió que el Golden cross (cercano, confirmado o reciente) **no** predice el
retorno posterior, y que el régimen Death sí trae más caídas fuertes (9,6 % de los días con
una caída mayor a 15 % en 60 sesiones, contra 5,7 %). Por eso las secciones dicen "por
cruzar" y no "oportunidad", y ninguna pantalla debe presentar el cruce como señal de compra.

## D8 · La pestaña David Trullás se queda como está (2026-11-28)
Reglas tomadas de un resumen de su clase en YouTube. Medidas en 65 activos (2000–2026, con
costos): la entrada larga con SMA 200/70/6 rindió entre 2,4 % y 5,2 % anual contra 14,3 % de
comprar y mantener; los cortos pierden; divergencias, objetivo del 66 % y filtro top-down no
mejoran el resultado. No se invierte más trabajo en ella hasta nueva decisión.

## D9 · P/E contra su promedio histórico: un solo dato (2026-11-28)
En Análisis Fundamental el P/E muestra un único comparativo (`prom. 33,5 · +19 %`), sin
gráfico ni texto. Si las ganancias crecieron o cayeron demasiado rápido para que el promedio
signifique algo (fuera de −25 % a +60 % anual), se muestra igual, marcado con asterisco.

## D10 · Destino: Docker en el Synology, para usarlo desde el celular y la oficina (2026-11-28)
Despliegue independiente (los archivos `docker-compose.prod.yml` ya existen, sin probar).
Se sube cuando el sistema se considere utilizable: (1) estructura de D2–D6, (2) velocidad
— guardar precios y fundamentales en vez de bajarlos de Yahoo cada vez —, (3) lista usable
en el celular, (4) acceso con clave real (hoy en local no hay; expuesto a Internet va con
Cloudflare Access delante), (5) despliegue probado. Las alarmas se hacen después de subir:
en la PC solo funcionan con la app abierta; en el NAS corre las 24 horas.

## Pendiente de decidir
- Tema claro opcional (hay propuesta de paleta; va al final).
- Análisis fundamental con Piotroski / Altman / DuPont (plan escrito, sin implementar).
- Qué funciones al estilo InvestingPro vale la pena construir (medir con historia antes).
