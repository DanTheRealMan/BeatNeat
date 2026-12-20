;; Oversized proposal
;;
;; A test component of the plugin world (assets/plugins/wit/plugin.wit), written by hand in the
;; WebAssembly text format. HOSTILE: it proposes a title with a 600-character reason, over a proposal's 500.
;; Built byte for byte with wasmtime's own text parser (the pinned wasmtime of the plugins add-on):
;;   uv run --frozen --extra plugins python scripts/plugin_test_components.py --write
;; TEST ONLY: it never ships.
(component
  (import "host" (func $host (param "frame" string) (result string)))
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
  (core func $host_low
    (canon lower (func $host)
      (memory (core memory $libc "memory")) (realloc (core func $libc "realloc"))))
  (core module $Main
    (import "libc" "memory" (memory 1))
    (import "host" "host" (func $host (param i32 i32 i32)))
    (data (i32.const 256) "{\"type\":\"ready\",\"api\":\"1.0\"}")
    (data (i32.const 320) "{\"type\":\"ok\"}")
    (data (i32.const 352) "{\"type\":\"results\"}")
    (data (i32.const 512) "{\"type\":\"results\",\"proposals\":[{\"track\":\"t1\",\"fields\":{\"title\":\"Example Title\"},\"reason\":\"Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. Too long. \"}]}")
    ;; The answer: a pointer to the (pointer, length) pair of the result string.
    (func $answer (param $ptr i32) (param $len i32) (result i32)
      (i32.store (i32.const 2048) (local.get $ptr))
      (i32.store (i32.const 2052) (local.get $len))
      (i32.const 2048))
    ;; Ask the host; its answer's (pointer, length) lands at 2056 and is not read.
    (func $ask (param $ptr i32) (param $len i32)
      (call $host (local.get $ptr) (local.get $len) (i32.const 2056)))
    (func $run_batch (result i32)
      (call $answer (i32.const 512) (i32.const 694)))
    ;; The host writes each frame's type first: {"type":"i... r... f... s...
    (func (export "handle") (param $ptr i32) (param $len i32) (result i32)
      (local $kind i32)
      (local.set $kind (i32.load8_u (i32.add (local.get $ptr) (i32.const 9))))
      (if (i32.eq (local.get $kind) (i32.const 105))
        (then (return (call $answer (i32.const 256) (i32.const 28)))))
      (if (i32.eq (local.get $kind) (i32.const 114)) (then (return (call $run_batch))))
      (if (i32.eq (local.get $kind) (i32.const 102))
        (then (return (call $answer (i32.const 352) (i32.const 18)))))
      (call $answer (i32.const 320) (i32.const 13))))
  (core instance $main (instantiate $Main
    (with "libc" (instance $libc))
    (with "host" (instance (export "host" (func $host_low))))))
  (func (export "handle") (param "frame" string) (result string)
    (canon lift (core func $main "handle")
      (memory (core memory $libc "memory")) (realloc (core func $libc "realloc"))))
)
