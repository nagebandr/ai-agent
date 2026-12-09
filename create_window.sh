#!/bin/sh
exec python3 - <<'PY'
import tkinter as tk

window = tk.Tk()
window.title("OLEG")
window.geometry("300x160")

tk.Label(window, text="OLEG", font=("Arial", 28)).pack(pady=16)
tk.Button(window, text="Закрыть", command=window.destroy).pack()
window.protocol("WM_DELETE_WINDOW", window.destroy)
window.after(30_000, window.destroy)
window.mainloop()
print("Окно OLEG закрыто.")
PY
