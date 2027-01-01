- **Un archivo que no se pudo restaurar** (0.8.65). El mensaje del lote y su fila en
  Actividad indican el nombre del archivo y el motivo. La fila de la operación de
  deshacer de ese archivo conserva el paso que falló.
- **Escrituras interrumpidas antes de la sustitución.** Si el archivo aún contiene
  exactamente sus bytes originales y la copia de seguridad contiene esos mismos bytes
  o no hay copia, Actividad muestra **Interrumpido antes de la sustitución**. Al volver
  a iniciar BeatNeat o elegir **Conciliar inventario**, se registra que no se realizó
  la sustitución. Puedes volver a aplicar la propuesta aprobada. Lo mismo ocurre con
  las escrituras de carátulas, las escrituras interrumpidas mientras se hacía la copia
  de seguridad y las operaciones de deshacer interrumpidas antes de terminar la copia.
  La copia incompleta se aparta y puedes volver a ejecutar la escritura o deshacer el
  cambio. Si se interrumpió la copia al deshacer un cambio de carátula, se resuelve así
  cuando el archivo sigue conteniendo exactamente la carátula escrita.
- **Escrituras sustituidas por otras posteriores.** Si el archivo cambió y se completó
  una escritura posterior en ese mismo archivo, Actividad muestra **Sustituido por una escritura posterior**
  y **Conciliar inventario** cierra la fila anterior. La copia de seguridad se queda
  donde está.
- **Escritura sustituida después de preparar una copia.** Una escritura puede
  detenerse después de preparar su copia, justo cuando iba a colocarla en su destino o,
  si se trata de una carátula, mientras restauraba el original. Supón que BeatNeat detecta la
  interrupción en el siguiente arranque y después empieza otra escritura del mismo archivo.
  Si esta parte exactamente de los bytes originales, el cambio interrumpido no quedó guardado.
  Actividad muestra **Sustituido por una escritura posterior**. La escritura interrumpida
  se da por cerrada en el siguiente arranque o al elegir **Conciliar inventario**. Si se
  trataba de un cambio de nombre, el nombre nuevo debe estar libre o corresponder al
  archivo que la escritura posterior trasladó allí. Si aún queda la copia terminada de
  la escritura interrumpida, se mueve a la subcarpeta `interrupted-stage` de la carpeta
  de recuperación. Un archivo identificado tanto por su unidad de red asignada
  (`M:\Music\...`) como por su ruta de red (`\\nas\music\Music\...`) cuenta como un solo archivo.
- **Copias que quedan después de la escritura.** Una copia oculta `.<file name>.rollback`
  junto al archivo solo se retira si contiene exactamente los bytes originales, que se
  conservan en la copia de seguridad. Las demás copias se dejan intactas. Una copia
  oculta sin terminar nunca se elimina. Se mueve a la subcarpeta
  `interrupted-stage\<operation id>` de la carpeta de recuperación junto con
  un archivo `receipt.json` que explica su procedencia. Quita esa subcarpeta cuando
  ya no la necesites.
- En Linux y macOS, BeatNeat vuelve a comprobar la copia sobrante en una carpeta privada
  antes de retirarla. Si otro archivo ocupa el nombre anterior, BeatNeat lo deja intacto.
  Si BeatNeat se detiene entretanto, el siguiente inicio devuelve la copia a su nombre
  anterior o termina de retirarla. Si no se puede crear una carpeta privada en la unidad,
  comprueba el cambio interrumpido en **Actividad**.
  En una carpeta de Windows compartida con un contenedor de Linux, BeatNeat puede tener
  que cerrar el archivo y volver a abrirlo después de moverlo. BeatNeat comprueba que
  sea el mismo archivo y que su contenido sea idéntico. Si la unidad no permite identificar
  el archivo, BeatNeat lo deja en su sitio.
- **Archivos en una carpeta oculta.** Cuando nada demuestra de quién son los archivos de una carpeta
  `.beatneat-recovery-…` o `.convert-…`, BeatNeat los deja allí. El siguiente inicio nombra la
  carpeta una vez. **Actividad** indica todos los lugares, incluidas las carpetas sin revisar
  y los archivos devueltos o apartados. Si una copia debe quedarse allí, BeatNeat la deja
  en la misma carpeta al volver a iniciarse. Conecta las unidades y comprueba el espacio en la
  carpeta de recuperación. El escaneo también encuentra carpetas antiguas. Compara los archivos
  con tus canciones antes de moverlos o borrarlos. Un archivo en su lugar anterior puede
  estar incompleto.
- Si los bytes de un archivo no coinciden ni con la escritura aprobada ni con el original,
  se mantiene el estado **Recuperación necesaria**.

Las filas antiguas con el estado **Recuperación necesaria** se vuelven a comprobar desde
el punto de control original de la transacción. Si en Windows o SMB solo cambió la marca
de tiempo, el cambio se acepta únicamente si siguen coincidiendo tanto el tamaño exacto
del archivo como el valor SHA-256. Si hay dudas sobre el contenido, el bloqueo se mantiene
y no se modifica ningún archivo. Para las demás filas, **Aplicar** o **Aprobar y aplicar ahora…**
registra una nueva autorización inmutable para la propuesta actual e inicia una transacción
aislada. Las pruebas de la recuperación anterior siguen disponibles en Actividad.
