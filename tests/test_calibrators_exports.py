def test_calibrators_package_exports_all_builtin_calibrators():
    import pocket_coffea.lib.calibrators.common as common

    for name in [
        "JetsCalibrator",
        "JetsSoftdropMassCalibrator",
        "HEM2018Calibrator",
        "METCalibrator",
        "ElectronsScaleCalibrator",
        "MuonsCalibrator",
        "default_calibrators_sequence",
    ]:
        assert name in common.__all__
        assert hasattr(common, name)
