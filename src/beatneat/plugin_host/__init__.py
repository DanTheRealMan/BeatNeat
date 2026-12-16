"""What runs one plugin: the WebAssembly engine and the plugin-host child process.

Everything in this package uses the standard library and wasmtime only, never the rest of
``beatneat``: the child process runs these files inside the operating system's sandbox
(``application/plugin_process``), where nothing else is readable. The app's own process imports
the same files (the engine runs in-process for ``application/plugin_wasm``).
"""
