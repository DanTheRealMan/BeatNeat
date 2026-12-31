- El cuadro de búsqueda encima de la lista (pulsa `/` para buscar) filtra por nombre
  de archivo o ruta, artista, título y álbum actuales y propuestos, proveedor, estado,
  texto de integridad de la duración y explicación de la propuesta. Si escribes varias
  palabras, deben coincidir todas. También puedes buscar archivos de origen dañados por
  el tipo de daño («mpeg header», «truncated»). Filtrar nunca modifica las propuestas guardadas.
- Las filas tienen un color neutro. Las seleccionadas se muestran en índigo claro.
- Haz clic con el botón derecho en una propuesta, o pulsa `Shift+F10` o la tecla Menú,
  para ver, agrupadas por finalidad, todas las acciones de la fila de decisiones, del
  menú de Aprobar y de **Más** que se aplican a la selección. Las opciones para volver
  a comprobar toda la cola y deshacer el último cambio siguen en Más. También encontrarás
  Reproducir, Abrir carpeta contenedora, Ver en Biblioteca, Copiar ruta, Sincronizar con
  Plex y las acciones de carátula de la propuesta. Consulta [Menús del botón derecho](the-desktop-app.md#right-click-menus).
- **Ficha al pasar el puntero.** Deja el puntero sobre una fila durante un segundo
  aproximadamente. A su lado aparecerá una ficha breve que resume la propuesta. Sigue al
  puntero a lo largo de la fila sin salirse de la ventana. Muestra el estado y el nombre
  del archivo (si está dañado, los daños aparecen primero), el veredicto, la fiabilidad
  actual y solo los valores que cambian. Primero verás el valor anterior tachado y
  después el nuevo. Si el álbum ya es correcto, la ficha lo indica. También verás hasta
  dos motivos en **Revisa antes de aprobar**. Primero aparece
  cualquier motivo para escuchar la canción, después las dudas sobre el archivo o la
  canción y, por último, las advertencias (y N más en «¿Por qué esta propuesta?»). La ficha incluye las fuentes que coinciden, las que
  discrepan y las que se usaron con las reglas comprobadas. Permanece abierta mientras
  el puntero esté encima. Se cierra al apartarlo, desplazarte por la lista o pulsar
  cualquier tecla. Si seleccionas varias filas y pasas el puntero sobre una de ellas, verás un
  resumen de la selección («3 por revisar · 1 para escuchar»). Al deshacer un cambio, la ficha muestra **Deshecho** y cuenta la canción aparte de las canciones de **Aplicadas**. Si la ficha es larga, coloca el puntero sobre ella para desplazarte por su contenido encima o debajo de la canción. La ficha nunca toma el foco del teclado (selecciona la
  fila y lee **¿Por qué esta propuesta?**), nunca escribe nada y solo se crea para la
  fila en la que detengas el puntero. En **Ajustes > Identificación e investigación > Revisión > Al pasar el puntero por una fila de Revisión**
  (`review_row_hover`) puedes elegir la ficha (opción predeterminada), un texto breve
  con la ruta y el veredicto o que no aparezca nada.

**Estados y colores de las filas.**

| Qué ves | Qué significa |
|---|---|
| Valores en índigo | Cambios pendientes de tu decisión. |
| Valores con contorno índigo | Al aprobar se fijaron los valores exactos. No se escribe nada hasta que apliques los cambios. |
| **Aplicada** o **Deshecho** | La propuesta se cerró cuando Aplicar escribió en el archivo. Deshacer restaura el archivo y deja cerrada esa propuesta, por lo que **Aprobar** y **Dejar como está** siguen sin estar disponibles. Elige **Más > Volver a investigar** para buscar una nueva propuesta. |
| **Nada que cambiar** | Todos los valores propuestos ya coinciden con los del archivo. El botón indica **Aprobar tal cual** (consulta [Aprobar tal cual](#approve-as-is)). Aún puedes elegir primero una carátula. |
| **Lista · Cambio de nombre o ruta** | Solo difieren el nombre de archivo o la ruta. La fila se mantiene así hasta que la apruebes. |
| **Hay que volver a comprobar el álbum** | Una regla anterior asignó al álbum el título de una colección. **Más > Volver a comprobar los álbumes seleccionados** inicia una investigación avanzada que puedes cancelar. En las propuestas pendientes también puedes aceptar las opciones mostradas con **Aprobar** o **Aprobar y aplicar ahora…**. **Aprobar todo**, en la Biblioteca, omite estas filas. |
| **El nombre del archivo no coincide** (fila con advertencia) | La canción identificada en la investigación no coincide con el nombre de archivo. Revisión muestra ambos nombres. Aprobar registra tus elecciones para Aplicar. Marca **Conservar** en la fila Nombre de archivo para mantener el nombre, o elige **Volver a investigar**. Si la investigación encuentra la misma canción, Revisión te lo indica. **Aprobar todo** omite estas filas. |
| Fila roja e indicador *Archivo de origen dañado · ...* | El archivo es un [archivo de origen dañado](#damaged-sources-manual-review). |
| Indicador *Comprobado con una versión anterior. Vuelve a comprobarlo.* | Una versión anterior de la comprobación de integridad leyó el archivo. El resultado guardado no se considera fiable y nunca se cuenta como daño. La [Comprobación de integridad](tools.md#integrity-check) lo actualiza. Aplicar vuelve a comprobar el archivo antes de escribir. Si no puede comprobarlo, lo omite con la indicación *Vuelve a comprobar primero*. |

Una decisión anterior ya aplicada nunca sustituye a una propuesta vigente más reciente
del mismo registro del inventario. Revisión solo muestra el candidato actual sobre el
que puedes actuar. La decisión anterior se conserva en Actividad. Escribir solo la
carátula mantiene la propuesta pendiente. Así puedes incrustar una carátula antes de
aprobar los metadatos y decidir después sobre ellos.

La comparación señala cambios exactos que pueden pasar inadvertidos a simple vista.
**Solo mayúsculas y minúsculas**, **Solo espacios**,
**Estilo de puntuación**, **Caracteres parecidos**,
**Caracteres invisibles** y **Mismas letras, distinta codificación**
explican las diferencias de estilo. Revisión señala los caracteres que cambian junto
al valor actual. **Conservar** mantiene el valor exacto del archivo, incluidos los
caracteres parecidos. Si solo cambia el estilo del apóstrofo, se conservan el nombre
del archivo y la carpeta.

Revisión propone la fecha más precisa que respaldan las pruebas de la edición.
Si el archivo ya contiene una fecha más completa que concuerda con esas pruebas, se
conserva. Una fecha provisional del 1 de enero puede quedar reducida al año.
Si las fechas no coinciden, tanto la aplicación de escritorio como el navegador
muestran las dos. Usa **Conservar** para mantener la fecha actual o aprueba la
propuesta. Aprobar todo usa la fecha propuesta salvo que marques **Conservar**.
La aprobación registra la elección para cuando apliques los cambios.

Si una aprobación anterior a la versión 0.8.65 solo recoge el año y el archivo tiene
una fecha más completa de ese mismo año, Revisión muestra la fecha más completa y
te pide que vuelvas a aprobarla. Aplicar deja esa pista en espera hasta que vuelvas
a aprobarla.

Una aprobación también puede contener un nombre de **Band's preferred spellings** de un artista
que tú escribes de otra forma en **Nombres de artistas**. Tu elección va primero: Aplicar no
escribe esa aprobación y dice por qué. Deshaz la aprobación y vuelve a aprobar la pista.

Si eliges una grafía más tarde y el artista aprobado sigue igual, ese mismo artista conserva también la grafía aprobada en los créditos del álbum. La elección explícita de conservar un campo sigue teniendo prioridad.

Revisión muestra un artista tal como lo escribe una aprobación: primero tu elección y después una
grafía preferida. Si eliges otra grafía después de que se mostraran las pistas, al aprobar varias
las de ese artista se quedan en Revisión y se indica por qué. Míralas de nuevo y apruébalas.

La comprobación del nombre de archivo reconoce los alias verificados del artista y
los nombres de archivo con los formatos `Artist - Album` o `Album - Track number - Title`
cuando coinciden con la propuesta.
