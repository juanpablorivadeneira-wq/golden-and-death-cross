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

## D11 · Análisis Fundamental sin notas: datos, tres revisiones y analistas como referencia (2026-11-28)
Revisada con las 20 acciones de la lista. Lo que se quitó y por qué:
- **Nota 1–10 de «Salud Fundamental».** Sumaba ocho umbrales genéricos con el mismo peso y nunca
  se pudo validar (no hay fundamentales históricos gratuitos). No distinguía: 11 de 20
  «Saludable», y daba 7/10 a una empresa con margen de 5 % y deuda de 197 %. La reemplaza la
  **Revisión básica**: ¿pierde dinero?, ¿deuda mayor a 200 % del patrimonio (salvo utilities,
  inmobiliarias y financieras)?, ¿quema caja (flujo libre y operativo negativos; no se aplica a
  financieras)? Cada una muestra su dato; lo que no se pudo revisar se dice. Pasar las tres no
  es una calificación.
- **Notas de analistas y de precio objetivo.** 16 de 20 decían «Comprar», ninguna «Vender», y el
  objetivo daba 10/10 a 16 de 20. Quedan como dos líneas de referencia, sin nota ni color.
- **Semáforo técnico.** No es análisis fundamental y contradecía a los otros sin síntesis.
  `technical.py` se conserva sin uso en pantalla.
- **Seis casillas que nunca tenían dato** (CAGR 5 años, WACC, ROIC−WACC, Altman, EPS 3–5 años,
  recompras netas) y las calculadoras de WACC, escenarios e informe, que dependían de supuestos
  escritos a mano.

Lo que se corrigió:
- **Flujo de caja libre** = flujo operativo − inversión, sumando los últimos 4 trimestres de los
  estados (o el último ejercicio si faltan trimestres, dicho en la ficha). El campo de Yahoo no
  cuadra con los estados: daba 3 B a MSFT con 60 B reales y a NFLX más que su flujo operativo.
  Si de los estados no sale el dato se muestra «Sin dato»; no se vuelve al de Yahoo. En ADR cuyo
  resumen viene en otra moneda que los estados (VALE), se convierte con la proporción entre los
  dos flujos operativos de 12 meses.
- **Crecimiento de ventas y utilidades**: Yahoo compara solo el último trimestre con el mismo de
  un año antes. Se rotula así.
- **P/E contra su promedio** (D9): el chip dice de cuántos años es el promedio (3–4, lo que da
  Yahoo). Bajo el promedio significa más barato que en ese período, no barato.

Reemplazar la revisión por Piotroski/Altman queda sin hacer: en empresas muy grandes casi todas
saldrían bien igual.

## D12 · Lo descargado se guarda en disco, en un archivo aparte de la base (2026-11-29)
Punto (2) de D10. Antes cada apertura de la app bajaba de Yahoo los 5 años de todos los
tickers (la pantalla principal pedía una revisión forzada) y cada ficha fundamental hacía
unas ocho consultas. Ahora:
- **`cache.db`, junto a `monitor.db`.** Guarda precios, el resumen de Yahoo, los estados
  financieros y lo de la SEC. Archivo aparte a propósito: todo se puede volver a bajar, así
  que no entra en los respaldos ni lleva migraciones (por eso no hubo V002). Si el formato
  cambia o el archivo se daña, se borra solo y se vuelve a llenar.
- **Vigencia por el reloj del mercado** (`market.vigente`). Lo bajado después del cierre
  (16:30 de Nueva York) sirve hasta la siguiente apertura: de noche y el fin de semana la
  app no sale a Internet. Con el mercado abierto se renueva cada 5 minutos, como antes.
  Cripto, divisas, futuros y otras bolsas no se congelan nunca. Los feriados no se conocen:
  ese día se comporta como una sesión normal.
- **Los estados financieros valen un día**; el resumen (precio, ratios, analistas) vale lo
  mismo que los precios. La ficha dice cuándo se consultó cada parte.
- **El botón «Actualizar» fuerza la descarga**; abrir la app, no. La revisión de las 17:00
  baja todo sola, porque lo guardado antes del cierre ya no vale.
- **Una sola descarga por ticker a la vez**: varias pantallas pidiendo lo mismo esperan a la
  primera en vez de repetirla.
- Se bajan 10 años de precios (antes 5); los gráficos y las señales siguen usando 5.
- Si Yahoo falla no se muestra lo guardado vencido: se informa el error, como antes. Mostrar
  precios viejos sin avisar se consideró peor que el error.

Medido con 15 fichas: primera consulta ~3 s cada una; con lo guardado, las 15 en 0,3 s.

## D13 · SEC EDGAR completa lo que Yahoo da corto (2026-11-29)
Fuente oficial, gratuita y sin clave (`sec_edgar.py`). Solo para empresas que presentan con
normas de EE. UU.; las extranjeras (VALE, NU) no traen trimestres y siguen con Yahoo. Se
usa para dos cosas, y en las dos **se comprueba contra Yahoo antes de usarla**:
- **EPS anual de 10 años, para el P/E promedio** (antes 3–4 años). El EPS de la SEC viene
  como se presentó en su día: se divide por los splits posteriores a cada informe. Solo se
  usa si coincide con Yahoo (±3 %) en los ejercicios que tienen las dos fuentes.
- **Flujo de caja de 12 meses.** Solo se usa si en el último ejercicio común el flujo
  operativo (±2 %) y el libre (±5 %) coinciden con Yahoo —las etiquetas de inversión cambian
  de una empresa a otra— y si llega al menos tan cerca de hoy como Yahoo. Resolvió el caso
  de Amazon: a Yahoo le faltaba un trimestre y la ficha mostraba +7,7 B del ejercicio 2025
  cuando los últimos 12 meses son −46,9 B. Coincidió en 13 de 15 empresas probadas; en las
  otras dos (NEE, SOFI) sigue el dato de Yahoo.

Cambios en el P/E promedio (ajusta D9 y D11):
- Un ejercicio con pérdidas ya no anula el comparativo: el promedio empieza después.
- Si el promedio largo no es fiable y el corto (solo Yahoo) sí, se muestra el corto. Pasa en
  empresas que hace diez años eran otra cosa (NFLX, MELI).
- Nueva causa de asterisco: promedio a más de 25 % de la mediana (pocos días con ganancias
  casi nulas lo disparan).

Lo demás de la ficha (histórico anual, métricas avanzadas, analistas) sigue saliendo de
Yahoo. La SEC pide que el programa se identifique: va un nombre genérico, sin datos
personales (`SEC_USER_AGENT`). Se apaga con `SEC_EDGAR=false`.

## D14 · Analistas con anillo y gráfico de precio objetivo (2026-11-29, ajusta D11)
A pedido, los analistas dejan de ser dos líneas de texto: un anillo con cuántos compran,
mantienen y venden, y un gráfico con el último año de precio seguido de los objetivos alto,
medio y bajo a 12 meses. Siguen siendo **datos publicados por terceros (Yahoo), sin nota**: la
app solo calcula el porcentaje entre cada objetivo y el precio de hoy, y la ficha lo dice. No
se calcula un precio objetivo propio: haría falta suponer crecimiento y tasa de descuento a
mano, que es lo que se quitó en D11.

## D15 · Guía de lectura: seis preguntas en orden, sin nota (2026-11-29)
La ficha lleva una guía (`guia_lectura.py`, cálculo puro con pruebas) que ordena sus datos en
seis preguntas: ¿gana dinero de verdad?, ¿aguanta un mal año?, ¿crece y puede seguir así?,
¿cuánto pagas por eso?, ¿qué está suponiendo el mercado? y ¿qué tan de acuerdo están los
analistas? Cada una se responde con una frase hecha con los datos de la empresa.
- **No es una nota ni un veredicto** (sigue D11): no suma puntos ni dice si comprar. Marca
  «Punto clave» en la pregunta más llamativa y «Para mirar» en las demás que tienen algo.
- **El P/E se dice bajo o alto contra su propio promedio** cuando ese promedio es comparable;
  si no, contra rangos generales (menos de 18, más de 35).
- **Reglas fijas y a la vista** en el módulo: caja libre bajo el 60 % de la utilidad, deuda
  sobre 100 % y 200 %, ventas bajo −2 %, sobre 15 % y sobre 40 %, objetivos de analistas
  separados 1,6 y 2,5 veces. Bancos, eléctricas e inmobiliarias tienen su propia lectura de
  caja y deuda. Los ETF no tienen guía.
- Límite conocido: el crecimiento es el del último trimestre contra el mismo de un año antes
  (lo que da Yahoo), así que un trimestre raro mueve la lectura; la frase lo advierte.

## D16 · El color del P/E sale de su propio promedio (2026-11-29, ajusta D9)
La fila del P/E ya no usa umbrales fijos (verde hasta 15, rojo desde 30): contradecía al chip
del promedio (NVDA en amarillo con −69 %). Una sola regla, `fundamental_research.pe_nivel`,
para la fila, el chip y la guía: verde si está 20 % o más por debajo de su promedio
comparable, rojo si está 20 % o más por encima, y sin color si está cerca, si el promedio
lleva asterisco o si no hay promedio. El chip pasa de ±10 % a ±20 %. Verde sigue queriendo
decir «más barato que en ese período», no «barato».

## D17 · Los colores de la ficha no contradicen a la revisión ni a la guía (2026-11-29)
Revisados con las 20 acciones. El color de cada fila avisa de la salud del negocio; lo que
se cambió:
- **P/S y PEG sin color.** El P/S salía rojo en las empresas más rentables (NVDA, MSFT, AAPL,
  AVGO) y verde en las más débiles (HIMS, VALE): un P/S alto es un margen alto. El PEG daba
  verde a casi todas porque premia cualquier crecimiento, dure o no.
- **Caja libre negativa por inversión: amarillo**, no rojo (AMZN, ORCL), como dice la revisión
  básica. En financieras la caja no lleva color (NU, SOFI).
- **Márgenes y ROE: rojo solo si pierde dinero.** Un margen bajo pero positivo es amarillo
  (MELI, TSLA, VALE salían en rojo junto a «Gana dinero ✓»).
- **Crecimiento: rojo solo con caída real** (ventas bajo −2 %, utilidades bajo −10 %), igual
  que la guía. TSLA con −0,2 % de ventas ya no es rojo.
- **Liquidez (current ratio): rojo desde 0,8**, no desde 1 (AMZN con 0,99 salía en rojo); en
  eléctricas, inmobiliarias y financieras, amarillo.
- **Payout 0 % sin color**: no reparte dividendos, no hay nada que calificar.

## D18 · En el teléfono: lista o detalle, y menú fijo abajo (2026-11-29)
Punto (3) de D10. Solo en pantallas de hasta 760 px; en la computadora no cambia nada.
- **Lista o detalle, nunca los dos** (`MobileDetail` en `groups.js`), en Cross Monitor, Radar
  y Análisis Fundamental: tocar un activo abre su gráfico o su ficha a pantalla completa, y
  «‹ Lista» o el botón atrás del teléfono vuelven a la lista. El detalle no se pide a Yahoo
  mientras la lista está a la vista. Trullás queda como estaba.
- **Las pestañas son un menú fijo abajo**, con icono y nombre corto, en las cuatro páginas.
- **La lista muestra el cambio del día** (`change_pct`: último cierre contra el anterior).
- Probado en pantalla de teléfono simulada; falta verlo en un teléfono real, que será posible
  con el despliegue en el Synology.

## D19 · Los ETF tienen su propia ficha (2026-11-30)
Un ETF no tiene ventas, deuda ni márgenes propios, así que la ficha de empresa no aplica. En
su lugar se muestra lo que lleva dentro, con datos de la gestora publicados por Yahoo
(`funds_data`, guardado un día en `cache.db` con la clave `fondo:`):
- Comisión anual, dividendo, P/E de la canasta, patrimonio y rendimiento (este año, 3 y 5 años).
- Sus 10 mayores posiciones con su peso (en dorado las que ya están en la lista; se abren al
  tocarlas) y el reparto por sectores.
- Guía de cuatro preguntas (`guia_lectura.construir_fondo`): qué compras, en qué sectores,
  cuánto cuesta tenerlo y qué tan caro está lo que lleva dentro. Marca la concentración: 10
  posiciones que suman 40 % o más, o un sector con 40 % o más.
Yahoo entrega los ratios de la canasta invertidos (ganancias ÷ precio) y la comisión en dos
unidades distintas; `_perfil_fondo` los deja todos como fracción. La composición llega con
retraso (último mes informado) y la ficha lo dice.

## D20 · Fechas a la vista y mudanza del historial de alertas (2026-11-30)
- Las fechas se muestran como `18-Nov-26` y el historial de alertas dice hace cuánto fue en
  días de calendario («hace 12 días»; desde 60 días en meses y desde 2 años en años). El
  «hace N sesiones» del último cruce sigue contando sesiones de bolsa.
- `POST /api/alerts/import` copia el historial de otra instalación (se le manda el `items` de
  su `GET /api/alerts`): conserva cuándo se registró cada alerta, no duplica y no notifica.
  Sirve para mudarse de la PC al NAS sin tocar archivos de la base.

## Pendiente de decidir
- Tema claro opcional (hay propuesta de paleta; va al final).
- Análisis fundamental con Piotroski / Altman / DuPont (plan escrito, sin implementar; ver D11).
- Qué funciones al estilo InvestingPro vale la pena construir (medir con historia antes).
