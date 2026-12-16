;; Wait on a WASI clock
;;
;; A test component of the plugin world (assets/plugins/wit/plugin.wit), written by hand in the
;; WebAssembly text format. HOSTILE: its run_batch waits three seconds on a WASI monotonic clock, inside the host, where the epoch deadline cannot interrupt it.
;; Built byte for byte with wasmtime's own text parser (the pinned wasmtime of the plugins add-on):
;;   uv run --frozen --extra plugins python scripts/plugin_test_components.py --write
;; TEST ONLY: it never ships.
(component
  (import "host" (func $host (param "frame" string) (result string)))
  (import "wasi:io/poll@0.2.0" (instance $poll
    (export "pollable" (type $p (sub resource)))
    (type $b (borrow $p))
    (export "[method]pollable.block" (func (param "self" $b)))
  ))
  (alias export $poll "pollable" (type $pollable))
  (import "wasi:clocks/monotonic-clock@0.2.0" (instance $clock
    (alias outer 1 $pollable (type $p))
    (export "pollable" (type (eq $p)))
    (type $o (own $p))
    (export "subscribe-duration" (func (param "when" u64) (result $o)))
  ))
  ;; Memory and a bump allocator the canonical ABI copies strings through.
  (core module $Libc
    (memory (export "memory") 1)
    (global $bump (mut i32) (i32.const 4096))
    (func (export "realloc") (param $old i32) (param $old_size i32) (param $align i32)
      (param $size i32) (result i32)
      (local $p i32)
      (local.set $p
        (i32.and
          (i32.add (global.get $bump) (i32.sub (local.get $align) (i32.const 1)))
          (i32.sub (i32.const 0) (local.get $align))))
      (global.set $bump (i32.add (local.get $p) (local.get $size)))
      (block $done
        (loop $grow
          (br_if $done
            (i32.le_u (global.get $bump) (i32.mul (memory.size) (i32.const 65536))))
          (if (i32.eq (memory.grow (i32.const 1)) (i32.const -1)) (then unreachable))
          (br $grow)))
      (local.get $p)))
  (core instance $libc (instantiate $Libc))
  (core func $block (canon lower (func $poll "[method]pollable.block")))
  (core func $subscribe (canon lower (func $clock "subscribe-duration")))
  (core module $Main
    (import "libc" "memory" (memory 1))
    (import "wasi" "block" (func $block (param i32)))
    (import "wasi" "subscribe" (func $subscribe (param i64) (result i32)))
    (data (i32.const 256) "{\"type\":\"ready\",\"api\":\"1.0\"}")
    (data (i32.const 320) "{\"type\":\"ok\"}")
    (data (i32.const 352) "{\"type\":\"results\"}")
    ;; The answer: a pointer to the (pointer, length) pair of the result string.
    (func $answer (param $ptr i32) (param $len i32) (result i32)
      (i32.store (i32.const 2048) (local.get $ptr))
      (i32.store (i32.const 2052) (local.get $len))
      (i32.const 2048))
    ;; The host writes each frame's type first: {"type":"i... r... f... s...
    (func (export "handle") (param $ptr i32) (param $len i32) (result i32)
      (local $kind i32)
      (local.set $kind (i32.load8_u (i32.add (local.get $ptr) (i32.const 9))))
      (if (i32.eq (local.get $kind) (i32.const 105))
        (then (return (call $answer (i32.const 256) (i32.const 28)))))
      (if (i32.eq (local.get $kind) (i32.const 114))
        (then
          (call $block (call $subscribe (i64.const 3000000000)))
          (return (call $answer (i32.const 352) (i32.const 18)))))
      (if (i32.eq (local.get $kind) (i32.const 102))
        (then (return (call $answer (i32.const 352) (i32.const 18)))))
      (call $answer (i32.const 320) (i32.const 13))))
  (core instance $main (instantiate $Main
    (with "libc" (instance $libc))
    (with "wasi" (instance (export "block" (func $block)) (export "subscribe" (func $subscribe))))))
  (func (export "handle") (param "frame" string) (result string)
    (canon lift (core func $main "handle")
      (memory (core memory $libc "memory")) (realloc (core func $libc "realloc"))))
)
