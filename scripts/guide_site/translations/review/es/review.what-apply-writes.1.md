## Qué escribe Aplicar

Si después de la aprobación cambia el tamaño del archivo o su fecha y hora de modificación,
**Aplicar** comprueba que siga siendo la grabación que aprobaste. Al cambiar una carátula,
renombrar un archivo o repararlo en BeatNeat, se actualiza la ficha de la Biblioteca, aunque
hayas editado el archivo en otro programa. Si la aprobación sigue siendo válida, BeatNeat
comprueba la grabación antes de usar esa aprobación. El Modo automático también hace esta comprobación antes
de escribir una carátula junto con las etiquetas. La vista previa deja intacto el archivo.
Puedes consultarla aunque otro programa tenga el control de la escritura. Si BeatNeat no puede
guardar el resultado en la Biblioteca, Aplicar vuelve a comprobar la grabación antes de escribir.

Si una canción cambia después de ver la vista previa, solicita otra aunque el sonido siga
coincidiendo. El mensaje de rechazo indica el archivo. Si han cambiado varias canciones, el
resumen nombra la primera e indica cuántas más han cambiado. Si falta una canción o contiene
otra grabación, la explicación también identifica esa canción. El Modo automático muestra la
selección actual cuando no puede determinar qué canción cambió. La vista previa enumera cada
canción que se omite.
Si esta comprobación impide que empiece la aplicación por lotes, no se ha escrito ningún
archivo y no hay nada que recuperar. Si un cambio interrumpe un lote en curso, abre
**Actividad** para ver dónde se detuvo.

En **Ajustes > Copias de seguridad y recuperación > Escrituras**, busca **Cuando otro programa
cambia un archivo**. **Omitir el archivo** mantiene el comportamiento habitual. **Volver a
leer y mostrar diferencias** compara el archivo con la vista previa y muestra los cambios del
título, el artista, el álbum y el género guardados en la Biblioteca si esas etiquetas están
disponibles. **Preguntar antes de volver a leer** ofrece esta comparación una vez para los
archivos omitidos. Cierra la ventana para omitirlos.

Por ejemplo, abre la vista previa de las etiquetas nuevas de dos canciones y guarda una de
ellas en otro programa. Cuando confirmes, BeatNeat puede modificar la otra canción y te indica
cuál ha omitido. Deshacer solo restaura la canción que modificó BeatNeat. Si después la
editaste de nuevo, se conserva tu última edición. Revisa las diferencias, analiza la canción y
abre otra vista previa antes de confirmar un nuevo cambio. Volver a leer no acepta la edición.

Al aplicar en lote, esto funciona con un máximo de 256 canciones si solo cambias etiquetas. El
modo automático, el cambio de nombre, la escritura de carátulas, la conversión de formato, el
tratamiento del sonido y la retirada de canciones de la biblioteca también pueden omitir una
canción modificada si las demás coinciden con la vista previa. Mantén abierta la vista previa
en la misma sesión. Si hay una lista compartida, un traslado de carpeta, un ajuste de álbum o
una carátula elegida en común, puede que necesites otra vista previa del grupo. Si BeatNeat no
puede comprobar un archivo, lee el motivo antes de volver a intentarlo.

Si pones en pausa la escritura en el taller de sonido, al continuar BeatNeat vuelve a comprobar
las canciones pendientes. Las ya procesadas siguen marcadas como terminadas. Los cambios que
hayas hecho durante la pausa se conservan.

En el modo de álbum, si guardaste etiquetas en otro programa antes de solicitar la vista
previa, esta muestra las etiquetas actuales. Al confirmar, Aplicar vuelve a comprobar la
grabación y guarda el resultado si coincide. Puedes usar la primera vista previa mientras
no cambien los archivos ni las propuestas del álbum.

BeatNeat analiza el sonido localmente con **fpcalc**. Una canción corta puede coincidir
exactamente aunque una etiqueta o una imagen hayan alterado la estimación de su duración.
Si la canción contiene al menos dos minutos de audio, BeatNeat comprueba además que el tiempo
de reproducción no difiera en más de dos segundos de una duración guardada. Dos versiones con
el mismo comienzo y duración pueden sonar distintas más adelante. Si se sustituye el archivo
por otro con el mismo tamaño y la misma fecha y hora de modificación, el cambio puede pasar
inadvertido.

Si otro programa está escribiendo en el archivo, ciérralo y solicita una nueva vista previa.
Si falta **fpcalc**, configúralo en **Ajustes > Identificación e investigación > Fingerprints (Huellas)**
y vuelve a solicitar la vista previa. Puedes conservar tu aprobación mientras tanto.

Si cambiaste el archivo en otro programa y después añadiste una carátula o cambiaste el
nombre de la canción en BeatNeat, la Biblioteca ya muestra los datos nuevos. La propuesta
sigue necesitando una comprobación de la grabación, incluso antes de la primera aprobación.
Retirar una aprobación, volver a analizar el mismo archivo o elegir **Aprobar todo** no evita
esa comprobación.

Si el sonido es distinto o BeatNeat no puede compararlo, **escucha la canción**. Comprueba
las etiquetas propuestas. Solo si son correctas, elige **Aprobar** para esa canción por separado.
Así aceptas el archivo en su estado actual. Si retiras la aprobación más adelante, la
comprobación de esa grabación sigue siendo válida.

El Modo automático indica cuántas grabaciones ha comprobado. Puedes pausar o detener el
proceso entre dos canciones. Si falta **fpcalc**, recibes un único aviso de configuración para
todas las canciones afectadas hasta que BeatNeat lo encuentre o cambie ese grupo de canciones.

El Modo automático marca la canción una sola vez para que la revises. Si se agotó el tiempo de
la comprobación, el Modo automático vuelve a intentarlo en la siguiente ejecución y continúa
si la grabación coincide. Si detectó otra grabación, espera a que revises la canción.
Reparar o recortar el audio después de editarlo fuera de BeatNeat también requiere una
aprobación nueva. Escucha el resultado antes de aprobarlo.

Cualquier cambio tras la confirmación exige una nueva vista previa, aunque solo hayan cambiado
las etiquetas.

**Aplicar** escribe únicamente los valores que ves de las etiquetas que gestiona BeatNeat,
incluida la fecha revisada del álbum original.

- Si faltan campos en la propuesta, se conservan el álbum, la fecha, el género y los créditos
  actuales. Un campo ausente nunca solicita una eliminación.
- Algunas etiquetas antiguas usan `0` como número de pista o disco para indicar «desconocido».
  El cero, las posiciones fuera de rango y los totales imposibles se consideran datos que faltan.
  No interrumpen la aplicación de los cambios aprobados ni se inventa un número de sustitución.
- Cada vez que aplicas cambios desde el escritorio, BeatNeat vincula una nueva instantánea de
  ejecución a una decisión aprobada. Si ya usó esa decisión para aplicar cambios o si los valores
  cambiaron, primero registra una decisión nueva. Los registros de recuperación anteriores
  siguen visibles. Si la aprobación aún no se ha usado ni ha cambiado, Actividad muestra una
  sola decisión con el estado **Aprobada** al elegir Aprobar y después Aplicar.
- **Eliminada** en la columna de la propuesta indica que Aplicar eliminará la fecha, el género,
  el número de pista y el total de pistas o el número de disco y el total de discos. Aprobar
  otro campo mantiene la eliminación prevista. Para mantener un valor, marca **Conservar** en
  ese campo y vuelve a aprobar la propuesta. Si cancelas la aplicación de los cambios, la
  aprobación sigue vigente y el archivo queda intacto.
- Al aplicar cambios o incrustar una carátula, BeatNeat comprueba que el audio sea realmente
  MPEG Layer III antes y después de preparar el archivo temporal. Si el audio es AAC/ADTS o
  cualquier otro formato y el archivo solo tiene la extensión `.mp3`, se rechaza aunque se
  pueda reproducir. El archivo preparado no pasa a su destino. Puedes seguir cambiando solo
  el nombre del archivo porque eso no modifica los datos multimedia. Antes de editar las
  etiquetas, usa la comprobación de integridad y un conversor de confianza para crear un archivo
  con el nombre y el formato de contenedor correctos.
