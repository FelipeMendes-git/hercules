import shutil
import sys

import pytest

from assistente_local import config, voz


@pytest.mark.skipif(sys.platform != "win32", reason="SAPI só existe no Windows")
def test_reserva_do_windows_tem_o_mesmo_genero(monkeypatch):
    class KokoroQuebrado:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("modelo corrompido")

    monkeypatch.setattr(voz.modelos, "kokoro_pronto", lambda: True)
    monkeypatch.setattr(voz, "VozKokoro", KokoroQuebrado)
    motor = voz.criar(config.Config().voz)  # padrão: Alex (masculina)
    assert isinstance(motor, voz.VozWindows) and motor.motor == "sapi"
    assert motor.nome_voz == "Daniel"
    for kokoro, windows in voz.RESERVA_WINDOWS.items():
        assert kokoro in voz.VOZES_KOKORO
        assert kokoro.startswith("pm_") == (windows == "Daniel")


@pytest.mark.skipif(sys.platform == "win32", reason="eSpeak é a reserva fora do Windows")
def test_reserva_do_linux_tem_o_mesmo_genero(monkeypatch):
    class KokoroQuebrado:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("modelo corrompido")

    monkeypatch.setattr(voz.modelos, "kokoro_pronto", lambda: True)
    monkeypatch.setattr(voz, "VozKokoro", KokoroQuebrado)
    monkeypatch.setattr(voz.shutil, "which", lambda nome: "/usr/bin/" + nome)
    motor = voz.criar(config.Config().voz)  # padrão: Alex (masculina); a config traz "Daniel"
    assert isinstance(motor, voz.VozEspeak) and motor.motor == "sapi"
    assert motor.nome_voz == voz.RESERVA_LINUX["pm_alex"]
    for kokoro, espeak in voz.RESERVA_LINUX.items():
        assert kokoro in voz.VOZES_KOKORO and espeak in voz.VOZES_ESPEAK
        assert kokoro.startswith("pm_") == ("+m" in espeak)


@pytest.mark.skipif(not (shutil.which("espeak-ng") or shutil.which("espeak")), reason="sem eSpeak no PC")
def test_espeak_sintetiza_de_verdade():
    audio = voz.VozEspeak("pt-br").sintetizar("Teste da voz de reserva.")
    assert len(audio) > 1000 and audio.dtype.name == "float32"
