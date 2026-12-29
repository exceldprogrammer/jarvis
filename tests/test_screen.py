"""Real mouse and keyboard on a real (virtual) screen. Run under a display."""
import os, sys, tkinter as tk
import pytest
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"): pytest.skip("no display", allow_module_level=True)

def test_mouse_and_keyboard(j, llm):
    root = tk.Tk(); root.geometry("400x300+100+100"); hits = []
    b = tk.Button(root, text="Save", command=lambda: hits.append(1)); b.place(x=50, y=50, width=100, height=40)
    e = tk.Entry(root); e.place(x=50, y=150, width=200)
    root.update(); root.focus_force(); e.focus_force(); root.update()
    call = lambda n, **a: j.tools.call(n, a, False)[0]
    x, y = b.winfo_rootx() + 50, b.winfo_rooty() + 20
    assert call("move_mouse", x=x, y=y).startswith("Mouse moved")
    assert f"x={x}, y={y}" in call("mouse_position")
    assert call("click") == "Clicked."; root.update(); assert hits == [1]
    w, h = root.winfo_screenwidth(), root.winfo_screenheight()
    llm.script = [f'```json\n{{"found": true, "x": {x/w*1000}, "y": {y/h*1000}}}\n```']
    assert "Clicked at" in call("click_on", target="Save"); root.update(); assert hits == [1, 1]
    assert llm.requests[0]["messages"][0]["images"][0][:5] == "iVBOR"
    llm.script = ['{"found": false}']; assert "could not find" in call("click_on", target="Zebra")
    e.focus_force(); root.update(); call("type_text", text="hello Jarvis"); root.update(); assert e.get() == "hello Jarvis"
    assert "off the screen" in call("move_mouse", x=99999, y=5)
    assert "Unknown keys" in call("press_keys", keys="ctrl+banana")
    root.destroy()
