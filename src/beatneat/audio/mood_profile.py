"""Coefficients fitted on the T0917 DEAM artist-disjoint fit and calibration splits.

Expanded-prompt CLAP uses the full cohort. emoMusic Valence uses 2014 artists
absent from 2013. Jamendo uses only the 2013 FMA tracks, and the binary heads
use the full cohort. Held-out scores were assessed after these coefficients
were frozen. This module includes only derived calibration parameters.
"""

from __future__ import annotations

from typing import Final

from beatneat.audio.mood_calibration import Calibration, MoodCalibration

MOOD_PROFILE: Final = "deam-clap-essentia-mood-axes-v1"
CALIBRATION: Final = MoodCalibration(
    energy=Calibration(
        offsets=(0.051439642906188965, 0.026416078209877018),
        centers=(0.08094487339258194, 0.037350915372371674),
        scales=(0.05674869567155838, 0.032834593206644058),
        weights=(
            2.0999522492146028,
            0.99473025381542357,
            -0.33609590138737289,
            0.56796254041666738,
            -0.51546373418630342,
        ),
    ),
    valence=Calibration(
        offsets=(-0.32101860642433167, -0.19795393943786621),
        centers=(0.2038898766040802, 0.35630574822425842),
        scales=(0.1408926397562027, 0.22441309690475464),
        weights=(
            1.2406975763079722,
            0.80554134577498226,
            -0.14962968833079557,
            0.23920300655630383,
            -0.20818556714860439,
        ),
    ),
    jamendo=Calibration(
        offsets=(-0.007327384315431118, -0.0034500458277761936),
        centers=(0.034371510148048401, 0.030946182087063789),
        scales=(0.025864353403449059, 0.02164057083427906),
        weights=(
            0.69755976368659611,
            0.30179235997808546,
            0.25693684611843487,
            0.113401553465868,
            -0.15063182217332083,
            -0.56862387117144608,
            0.62329313397106367,
        ),
    ),
    binary=Calibration(
        offsets=(-0.78545725345611572, -0.12510694563388824),
        centers=(0.4423828125, 0.40723076462745667),
        scales=(0.43226060271263123, 0.26433089375495911),
        weights=(
            0.12429558646392684,
            0.13713662313150221,
            0.45774763991976508,
            0.28605334883910666,
            -0.72425386504658473,
            -0.11220063159684046,
            0.55350853746591677,
        ),
    ),
)
