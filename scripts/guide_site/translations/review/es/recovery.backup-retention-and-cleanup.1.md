## Conservación y limpieza de copias de seguridad

Tú decides siempre cuándo retirar las copias de seguridad. La limpieza nunca se ejecuta
de forma programada ni al guardar los ajustes.

**Liberar espacio de recuperación…** está en Ajustes > Copias de seguridad y recuperación,
debajo de **Uso actual de las copias de seguridad**.
Permite retirar las copias de seguridad de cambios antiguos, una página cada vez.

1. Elige la antigüedad en **Cambios de hace más de**. El valor inicial
   es el plazo de conservación de las copias. Elige también qué quieres retirar.
   **Solo las copias que Deshacer ya no necesita · Recomendado**
   es la opción predeterminada en cada ejecución. Incluye los cambios que fallaron, se
   revirtieron o ya deshiciste. Cada cambio que aún puedas deshacer conserva su copia.
   Si eliges **También las copias para deshacer cambios antiguos**,
   ya no podrás deshacer esos cambios. Esta opción nunca se guarda ni se selecciona automáticamente.
2. **Vista previa** consulta el plan en segundo plano. Muestra la fecha límite,
   a cuántos cambios corresponden las copias que se quitarán, cuántos archivos y bytes
   se retirarán, el espacio que recuperarás, cómo afectará a Deshacer, adónde irán las
   copias y cuántas copias antiguas quedarán para la siguiente ejecución (hasta 10 000
   cambios cada vez, empezando por los más antiguos). Con la opción segura también verás
   cuántos cambios antiguos conservan sus copias porque Deshacer aún las necesita.
3. **Liberar N GiB…** pide una sola confirmación de tipo «remove», vuelve
   a validar cada archivo del plan y retira exactamente esos archivos. Las copias de
   una carpeta local van a la Papelera de reciclaje de Windows. Las de un recurso
   compartido de red se retiran de la carpeta de recuperación porque la Papelera de
   Windows no puede recibirlas. Es posible que el NAS las conserve en su propia papelera
   hasta que se vacíe. Si BeatNeat encuentra una carpeta `@Recycle` en el recurso
   compartido, la indica en la ventana. Quizá no recuperes el espacio hasta que se
   vacíe esa papelera.

Las tres herramientas de limpieza repiten las comprobaciones cuando confirmas. Si desde
la vista previa ha empezado un lote que aún necesita alguna de esas copias, no se retira
nada. Vuelve a abrir la vista previa para ver qué se puede retirar.

Hay dos herramientas más para limpiar las copias de seguridad.
**Revisar copias que se pueden eliminar…** elimina las copias
de forma permanente.

1. **Revisar copias que se pueden eliminar…** realiza una
   simulación de solo lectura. Excluye las transacciones recientes, las incompletas,
   las que requieren recuperación y las que aún puedes deshacer. Muestra el número
   exacto de operaciones, archivos y bytes.
2. A continuación se pide una segunda confirmación con un botón ámbar. Al confirmar,
   BeatNeat vuelve a validar todo el plan, rechaza enlaces y puntos de reanálisis de
   Windows y se detiene sin cambiar nada si se modificó algún archivo del plan.
3. La limpieza elimina únicamente los archivos concretos que pertenecen a cada transacción
   y las carpetas de operaciones que quedan vacías al hacerlo.

**Puedes pausar y reanudar la simulación.** En una biblioteca grande lleva tiempo.
La lectura del registro de 241 000 transacciones tardó entre 17 y 20 s. Comprobar una
página de carpetas (hasta 10 000) llevó unos segundos más en un disco local y más tiempo
en un recurso compartido de red.

- **Pausar** detiene la simulación antes de la siguiente carpeta de copias, una vez leído
  el registro. Las listas de carpetas comprobadas y pendientes se guardan en disco
  incluso si cierras BeatNeat. La barra de actividad muestra la simulación en pausa con
  el mensaje «N de M carpetas de copias de seguridad procesados».
- **Reanudar** vuelve a leer el registro para actualizar el plan y comprueba solo las
  carpetas pendientes. También puedes elegir **Revisar copias que se pueden eliminar…**,
  que te permite elegir entre **Reanudar desde N de M** y **Empezar de nuevo**. Al reanudar,
  obtienes el mismo plan que si no hubieras pausado la simulación. La limpieza sigue
  requiriendo tu confirmación.
- **Cancelar…** pide confirmación antes de descartar la lista de carpetas comprobadas.
  La simulación no modifica nada, así que no hay nada que deshacer.
- Si desde la pausa cambió la carpeta de copias o el valor de **Conservación en días**,
  Reanudar te lo indica y la simulación sigue en pausa. **Empezar de nuevo** repite la
  revisión con el nuevo ajuste.

Cuando ninguna copia ha superado el plazo de conservación, el estado distingue ese
resultado de lo que haría **Borrar todo**. La política de conservación
mantiene las pruebas que necesita Deshacer. En cambio, Borrar todo retira expresamente la
opción de deshacer todas las transacciones finalizadas que sea seguro limpiar. El estado
muestra por separado las carpetas, archivos y bytes que se pueden retirar y los protegidos.
