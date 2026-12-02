from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from experiments.study_design.qualification_budget import (
    AMENDMENT, ARM_AMENDMENT, ARM_COLLECTION_DATES, ARM_EXECUTION_ENVIRONMENT,
    ARM_HISTORICAL_COHORT, ARM_PRIOR_CLAIMS, ARM_QUALIFICATION_DATE,
)
from scripts.offhost_main_evaluation import acquisition_architecture,execution_environment
from scripts.replay_public_application import verify_execution_architecture
from scripts.research_network import CLIENT_DISTRIBUTIONS


def arm_sample():
    return deepcopy({
        'campaign_id':'reserved-arm-v1','qualification_attempt_limit':4,
        'qualification_budget_dates_utc':[row['day'] for row in ARM_PRIOR_CLAIMS]+[ARM_QUALIFICATION_DATE],
        'qualification_dates_utc':[ARM_QUALIFICATION_DATE],'qualification_amendment':ARM_AMENDMENT,
        'collection_dates_utc':ARM_COLLECTION_DATES,'day_count':20,'historical_cohort':ARM_HISTORICAL_COHORT,
        'execution_environment':ARM_EXECUTION_ENVIRONMENT,'additional_spending_limit':0,
        'qualification_date_mode':'complete_profile_and_loaded_full_panel',
        'full_qualification_cases_per_application':66,'qualification_excluded_from_main':True,'replacement_attempts':False,
    })


def legacy_samples():
    return [
        {'qualification_attempt_limit':2,'qualification_budget_dates_utc':['2026-11-07','2026-11-08']},
        {'qualification_attempt_limit':3,'qualification_budget_dates_utc':['2026-11-07','2026-11-08','2026-11-13'],
         'qualification_dates_utc':['2026-11-13'],'qualification_amendment':deepcopy(AMENDMENT),
         'campaign_id':'reserved-main-v2','day_count':20,'qualification_date_mode':'complete_profile_and_loaded_full_panel'},
    ]


def registration(arch):
    archive,checksum=CLIENT_DISTRIBUTIONS[arch]
    return {'client_architecture':archive,'client_tarball_sha256':checksum}


def arm_report(machine='aarch64'):
    return {'authorization':{'runner_arch':'ARM64','machine':machine},'platform':'Linux-6.14.0-'+machine+'-with-glibc2.39'}


class ReplayArchitectureContracts(unittest.TestCase):
    def test_arm_cohort_accepts_only_its_explicit_pin_and_native_host(self):
        for machine in ('aarch64','arm64'):
            with self.subTest(machine=machine):
                verify_execution_architecture(arm_sample(),registration('ARM64'),arm_report(machine))

    def test_arm_receipt_rejects_missing_architecture_wrong_architecture_or_wrong_pin(self):
        correct=registration('ARM64')
        for receipt in ({'client_tarball_sha256':correct['client_tarball_sha256']},
                {**correct,'client_architecture':'amd64'},
                {**correct,'client_tarball_sha256':CLIENT_DISTRIBUTIONS['X64'][1]},registration('X64')):
            with self.subTest(receipt=receipt),self.assertRaises(ValueError):
                verify_execution_architecture(arm_sample(),receipt,arm_report())

    def test_arm_pin_cannot_hide_missing_or_contradictory_actual_host_metadata(self):
        good=arm_report()
        invalid=[{}, {'platform':good['platform']},
            {**good,'authorization':{'runner_arch':'ARM64'}},
            {**good,'authorization':{'runner_arch':'X64','machine':'aarch64'}},
            {**good,'authorization':{'runner_arch':'ARM64','machine':'x86_64'}},
            {**good,'platform':'Linux-6.14.0-x86_64-with-glibc2.39'},
            {**good,'local':{'machine':'x86_64'}},{**good,'runner_arch':'X64'}]
        for report in invalid:
            with self.subTest(report=report),self.assertRaises(ValueError):
                verify_execution_architecture(arm_sample(),registration('ARM64'),report)

    def test_both_legacy_budgets_accept_original_amd64_receipt_without_architecture(self):
        report={'platform':'Linux-6.11.0-x86_64-with-glibc2.39'}
        for sample in legacy_samples():
            for receipt in (registration('X64'),{'client_tarball_sha256':CLIENT_DISTRIBUTIONS['X64'][1]}):
                with self.subTest(limit=sample['qualification_attempt_limit'],receipt=receipt):
                    verify_execution_architecture(sample,receipt,report)

    def test_legacy_budgets_do_not_accept_arm_receipt_or_arm_pin(self):
        for sample in legacy_samples():
            for receipt in (registration('ARM64'),{**registration('X64'),'client_architecture':'arm64'},
                    {'client_tarball_sha256':CLIENT_DISTRIBUTIONS['ARM64'][1]}):
                with self.subTest(limit=sample['qualification_attempt_limit'],receipt=receipt),self.assertRaises(ValueError):
                    verify_execution_architecture(sample,receipt,{})

    def test_legacy_pin_does_not_override_contradictory_retained_host_metadata(self):
        for report in (arm_report(),{'platform':'Linux-6.14.0-aarch64-with-glibc2.39'},
                {'authorization':{'machine':'arm64'}},{'local':{'runner_arch':'ARM64'}}):
            with self.subTest(report=report),self.assertRaises(ValueError):
                verify_execution_architecture(legacy_samples()[0],registration('X64'),report)


class AcquisitionArchitectureContracts(unittest.TestCase):
    def test_actual_arm_machine_and_runner_arch_are_retained(self):
        for machine in ('aarch64','arm64'):
            with self.subTest(machine=machine),patch.dict('os.environ',{'RUNNER_ARCH':'ARM64'}),patch('scripts.offhost_main_evaluation.platform.machine',return_value=machine):
                self.assertEqual(acquisition_architecture(arm_sample()),{'runner_arch':'ARM64','machine':machine})

    def test_runner_label_or_native_machine_alone_cannot_authorize_arm_acquisition(self):
        for arch,machine in (('X64','aarch64'),('ARM64','x86_64'),('','aarch64'),('ARM64','')):
            with self.subTest(arch=arch,machine=machine),patch.dict('os.environ',{'RUNNER_ARCH':arch}),patch('scripts.offhost_main_evaluation.platform.machine',return_value=machine),self.assertRaises(ValueError):
                acquisition_architecture(arm_sample())

    def test_historical_sample_validation_preserves_original_runtime_contract(self):
        for sample in legacy_samples():
            self.assertEqual(acquisition_architecture(sample),{})

    def test_wrong_arm_host_stops_before_public_claim_or_source_work(self):
        permission=SimpleNamespace(artifacts={'sample_plan':arm_sample()})
        with patch('scripts.offhost_main_evaluation.platform.system',return_value='Linux'),patch('scripts.offhost_main_evaluation.platform.machine',return_value='x86_64'),patch.dict('os.environ',{'RUNNER_ARCH':'ARM64'}),patch('scripts.offhost_main_evaluation.GitHub') as api,patch('scripts.offhost_main_evaluation.subprocess.run') as command:
            with self.assertRaisesRegex(ValueError,'actual native ARM64'):
                execution_environment(permission,ARM_QUALIFICATION_DATE,True)
            api.assert_not_called();command.assert_not_called()


if __name__=='__main__':unittest.main()
