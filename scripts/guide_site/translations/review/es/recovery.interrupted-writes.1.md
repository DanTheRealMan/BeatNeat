## Escrituras interrumpidas

Una escritura puede interrumpirse si un programa como Plex abre de inmediato el archivo
nuevo o si BeatNeat o su servidor de automatización se cierran en pleno Modo automático.
BeatNeat completa o da por cerrada la escritura cuando los bytes demuestran lo ocurrido.
En caso contrario, la deja en el estado **Recuperación necesaria**.

- **Escritura de etiquetas interrumpida por otro programa.** Si el archivo ya contiene
  exactamente los bytes aprobados y la copia de seguridad coincide exactamente con el
  original, la escritura se registra como completada. Esto ocurre de inmediato durante
  la aplicación de los cambios o en Modo automático, o bien en el siguiente arranque.
  Si una fila indica **Escritura realizada sin registrar**, **Conciliar inventario**
  registra la escritura y actualiza la Biblioteca y Revisión sin escribir en el archivo.
- **Escritura de carátulas.** Ocurre lo mismo si el archivo contiene exactamente la
  carátula nueva y la copia de seguridad contiene el original. En un recurso compartido
  de red, el archivo sustituido puede recibir otro identificador y otra marca de tiempo.
  La escritura se registra como completada en el siguiente arranque o al elegir
  **Conciliar inventario**. Si la escritura se estaba revirtiendo o cambió el archivo
  o la copia de seguridad, se mantiene el estado **Recuperación necesaria**.
- **El nombre anterior sigue apareciendo tras un cambio de nombre** (0.8.65). En un
  recurso compartido de red, el nombre anterior puede seguir visible unos instantes
  después de eliminar el original si otro programa aún tiene abierto el archivo.
  Aplicar y Renombrar vuelven a comprobarlo durante unos cinco segundos. Si el nombre
  sigue apareciendo pero ya no se puede abrir el archivo, la eliminación está en curso.
  La escritura se registra como completada y se añade una nota. Solo se considera
  que el archivo no se ha eliminado si sigue ahí y se puede abrir.
- **Conversiones y nivelaciones de volumen cuya unidad dejó de estar disponible** (0.9.9).
  Conecta la unidad y vuelve a iniciar BeatNeat. Entonces termina la canción o restaura el
  original. Hasta ese momento, la fila de Actividad indica el original que está en la carpeta
  de recuperación. Si otro archivo ocupa el lugar de la canción, se queda como está. Muévelo
  a otro sitio y la operación seguirá al deshacer o en el siguiente arranque. Si falta la
  carpeta de recuperación, la fila indica cuál es.
- **Una canción convertida que cambiaste después** (0.9.9), por ejemplo en sus etiquetas, se
  queda como está cuando intentas deshacer la conversión. La fila indica el original que está
  en la carpeta de recuperación.
  - Si eliminaste la canción convertida, Deshacer restaura el original.
  - Si la canción convertida tiene ahora otro nombre, Deshacer no cambia nada e indica dónde
    está. La fila indica también la copia del original.
  - Si tiene ahora otro nombre y además la cambiaste, BeatNeat no puede distinguirla de otra
    canción. Deshacer restaura el original y los dos archivos se quedan.
  - Si la conversión conservó el original y después lo eliminaste, Deshacer no cambia nada.
    La canción convertida es la última que te queda. La fila indica la copia que está en la
    carpeta de recuperación.
- **Lotes detenidos** (0.8.65). Un lote solo queda en espera mientras alguno de sus
  archivos necesite recuperación. Una vez resueltos todos los archivos, el lote se
  cierra en el siguiente arranque o al elegir **Conciliar inventario**. Selecciona el
  lote junto con sus archivos para cerrarlos todos a la vez. El lote cerrado indica
  cuántos archivos se escribieron, cuántos se restauraron y cuántos quedaron sin empezar.
- **Canciones movidas cuya lista de reproducción no se actualizó** (0.9.9). BeatNeat cambia
  las líneas de una lista junto con la última canción del lote. Si BeatNeat se cerró antes,
  en el siguiente arranque devuelve a las canciones sus nombres anteriores para que la lista
  vuelva a funcionar.
  - Si una canción no puede volver a su nombre anterior o si cambiaste después las líneas de
    la lista, no se mueve nada. El aviso sigue en **Pendiente** e indica de qué lista se trata.
  - Si Plex o Navidrome está conectado, el aviso también se queda y eres tú quien deshace el
    lote mientras ese servidor está en marcha. Así, las canciones conservan allí sus
    reproducciones, sus valoraciones y sus posiciones en las listas.
  - Elige **Deshacer todo lo escrito por este lote…** en la fila del lote en Actividad o corrige
    la lista tú mismo. El aviso se cierra cuando ninguna línea indica ya una ubicación anterior.
- **Deshacer todo lo escrito por este lote** (0.8.65). Si la aplicación de un lote se
  detuvo y se conservaron los archivos escritos, su fila ofrece **Deshacer todo lo escrito por este lote…**.
  Durante la comprobación de archivos, la línea de estado lleva la cuenta. Si se
  repararon algunos archivos antes de escribir las etiquetas del lote, tú eliges si
  quieres deshacer también las reparaciones. Como siempre al deshacer cambios, se
  conservan las reparaciones salvo que indiques lo contrario. La confirmación indica
  qué se conserva y enumera todos los archivos del más reciente al más antiguo.
  Cada archivo se restaura desde su copia de seguridad verificada en su ubicación
  anterior mediante su propia operación de deshacer. En la barra de actividad y en
  Inicio, la tarea ofrece **Pausar**, **Reanudar** y **Cancelar…**.
  - Si un archivo cambió desde que se escribió en el lote o carece de copia de seguridad
    para restaurarlo, se deja como está y se indica el motivo. Los demás sí se restauran.
    Si la carpeta de la copia de seguridad no responde porque un recurso compartido no
    está disponible, el archivo también se deja como está. Cuando la carpeta responda,
    volverá a aparecer la opción de restaurarlo.
  - Si el servidor de automatización tiene el control de la escritura, la operación se
    ejecuta allí, como las demás acciones de deshacer de Actividad. Si otro programa tiene
    el control, el botón sigue disponible y su descripción emergente dice por qué. Un clic
    indica quién escribe y, si es posible, pregunta si esta ventana debe pasar a escribir.
  - Solo se restauran los archivos que figuraban en la confirmación. Si un archivo
    quedó listo después, tendrá que esperar a la siguiente confirmación.
  - Al terminar, la fila del lote aplicado indica qué se restauró y qué archivos
    quedaron pendientes, con el motivo de cada uno.
  - Si vuelves a ejecutar la operación, solo se restaura lo que queda. Mientras se
    ejecuta, el lote indica que se está deshaciendo y se rechaza un segundo intento.
    Si la operación se detuvo al cerrar BeatNeat, se da por cerrada en el siguiente
    arranque o al elegir **Conciliar inventario**.
  - La opción no aparece si se escribió todo el lote (en ese caso puedes usar su propio
    botón **Deshacer…**), si ya se restauró por completo, si no se escribió nada o si
    ninguno de sus archivos tiene copia de seguridad para restaurarlo. La fila explica
    el motivo.
