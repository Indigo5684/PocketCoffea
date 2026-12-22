'''
Nice code to build the JEC/JER and JES uncertainties taken from
https://github.com/andrzejnovak/boostedhiggs/blob/master/boostedhiggs/build_jec.py
'''

import importlib.resources
import contextlib
from coffea.lookup_tools import extractor
from coffea.jetmet_tools import JECStack, CorrectedJetsFactory, CorrectedMETFactory
import gzip
import os
import cloudpickle


def _jet_factory_factory(files,jec_name_map):
    ext = extractor()
    ext.add_weight_sets([f"* * {file}" for file in files])
    ext.finalize()
    jec_stack = JECStack(ext.make_evaluator())
    return CorrectedJetsFactory(jec_name_map, jec_stack)


def build(params, filter_years=None):
    '''
    Build the factory objects from the list of JEC files for each era
    for ak4 and ak8 jets and same them on disk in cloudpikle format
    '''
    factories = {"MC": {}, "Data": {}}
    for jet_type, years in params.jet_types["MC"].items():
        factories["MC"][jet_type] = {}
        for year, files in years.items():
            if filter_years and year not in filter_years:
                continue
            print(f"Creating {jet_type} jet calibrator for {year} (MC)")
            factories["MC"][jet_type][year] = _jet_factory_factory(files, params.jec_name_map_MC)
    # For data the corrections are by ERA
    for jet_type, years in params.jet_types["Data"].items():
        factories["Data"][jet_type] = {}
        for year, eras in years.items():
            if filter_years and year not in filter_years:
                continue
            factories["Data"][jet_type][year] = {}
            for era, files in eras.items(): 
                print(f"Creating {jet_type} jet calibrator for {year} in era: {era} (DATA)")
                factories["Data"][jet_type][year][era] = _jet_factory_factory(files, params.jec_name_map_Data)

            
    os.makedirs(os.path.dirname(os.path.abspath(params.factory_file)), exist_ok=True)
    with gzip.open(params.factory_file, "wb") as fout:
        cloudpickle.dump(factories, fout)



if __name__ == "__main__":
    from omegaconf import OmegaConf
    from pocket_coffea.parameters import defaults  # to define the macros for the config
    import sys
    if len(sys.argv) < 2:
        raise Exception(
            "The script requires at least one argument for the params file: "
            "python -m pocket_coffea.utils.build_jets_calibrator <params.yaml>"
        )

    params = OmegaConf.load(sys.argv[1])
    if 'jets_calibration' not in params or 'default_jets_calibration' not in params:
        raise Exception("The provided configuration file does not contain the key 'jets_calibration' or 'default_jets_calibration' defaults")

    #building all the configurations
    defaults_calib = params.default_jets_calibration
    factory_configuration = {
        "MC": defaults_calib.factory_configuration_MC,
        "Data": defaults_calib.factory_configuration_Data,
    }
    print("Available jet types MC ", list(factory_configuration["MC"].keys()))
    print("Available jet types Data ", list(factory_configuration["Data"].keys()))

    # One factory file is built for each calibration label, with every jet type
    # (MC and Data) that defines that label. The jet types do not all define the same labels.
    # The user can mix the calibration labels/types for each jet type in the specific config
    labels = []
    for configuration in factory_configuration.values():
        for jet_type_labels in configuration.values():
            for label in jet_type_labels:
                if label not in labels:
                    labels.append(label)

    for label in labels:
        print(f"Preparing configurator: {label}")
        conf = {
            "factory_file": f"{defaults_calib.factory_files_dir}/jets_calibrator_{label}.pkl.gz",
            "jet_types": {
                kind: {
                    # resolved here: the defaults interpolate across eras from the root of params
                    jet_type: OmegaConf.to_container(jet_type_labels[label], resolve=True)
                    for jet_type, jet_type_labels in configuration.items()
                    if label in jet_type_labels
                }
                for kind, configuration in factory_configuration.items()
            },
            "jec_name_map_MC": OmegaConf.to_container(defaults_calib.jec_name_map_MC, resolve=True),
            "jec_name_map_Data": OmegaConf.to_container(defaults_calib.jec_name_map_Data, resolve=True),
            }
        build(OmegaConf.create(conf))
