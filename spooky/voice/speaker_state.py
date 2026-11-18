"""
Whether the default speakers are muted or at zero, so an answer isn't spoken into
silence (HeyClicky handles a muted Mac too). Reads Windows' Core Audio; it never
changes anything. If it can't tell, it says not muted.
"""

import logging
from ctypes import HRESULT, POINTER, byref, c_float, c_uint
from ctypes.wintypes import BOOL, DWORD

logger = logging.getLogger(__name__)

E_RENDER = 0
E_MULTIMEDIA = 1
CLSCTX_ALL = 23


def is_default_speaker_silent() -> bool:
    try:
        import comtypes
        from comtypes import COMMETHOD, GUID, IUnknown

        class IAudioEndpointVolume(IUnknown):
            _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
            # Only what's used, but the slots before it have to be there: COM calls by position.
            _methods_ = [
                COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], POINTER(IUnknown), "notify")),
                COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], POINTER(IUnknown), "notify")),
                COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint), "count")),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float, "level"), (["in"], POINTER(GUID), "context")),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float, "level"), (["in"], POINTER(GUID), "context")),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float), "level")),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "level")),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint, "channel"), (["in"], c_float, "level"), (["in"], POINTER(GUID), "context")),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint, "channel"), (["in"], c_float, "level"), (["in"], POINTER(GUID), "context")),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint, "channel"), (["out"], POINTER(c_float), "level")),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint, "channel"), (["out"], POINTER(c_float), "level")),
                COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL, "mute"), (["in"], POINTER(GUID), "context")),
                COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL), "mute")),
            ]

        class IMMDevice(IUnknown):
            _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
            _methods_ = [
                COMMETHOD(
                    [],
                    HRESULT,
                    "Activate",
                    (["in"], POINTER(GUID), "interface_id"),
                    (["in"], DWORD, "context"),
                    (["in"], POINTER(DWORD), "activation_parameters"),
                    (["out"], POINTER(POINTER(IAudioEndpointVolume)), "interface"),
                ),
            ]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            _methods_ = [
                COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_uint, "data_flow"), (["in"], DWORD, "state_mask"), (["out"], POINTER(POINTER(IUnknown)), "devices")),
                COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_uint, "data_flow"), (["in"], c_uint, "role"), (["out"], POINTER(POINTER(IMMDevice)), "device")),
            ]

        comtypes.CoInitialize()
        try:
            device_enumerator = comtypes.CoCreateInstance(
                GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=IMMDeviceEnumerator, clsctx=CLSCTX_ALL
            )
            speakers = device_enumerator.GetDefaultAudioEndpoint(E_RENDER, E_MULTIMEDIA)
            interface_id = IAudioEndpointVolume._iid_
            endpoint_volume = speakers.Activate(byref(interface_id), CLSCTX_ALL, None)
            return bool(endpoint_volume.GetMute()) or endpoint_volume.GetMasterVolumeLevelScalar() < 0.01
        finally:
            comtypes.CoUninitialize()
    except Exception as error:
        logger.debug("Couldn't read the speaker state (%s)", type(error).__name__)
        return False
