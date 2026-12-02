from copy import deepcopy
from datetime import date,datetime,timezone
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from experiments.heldout_tasks.main_design import cells
from experiments.study_design.decision import scenarios
from experiments.study_design.qualification_budget import (
    ARM_AMENDMENT,ARM_COLLECTION_DATES,ARM_EXECUTION_ENVIRONMENT,ARM_HISTORICAL_COHORT,
    ARM_PRIOR_CLAIMS,ARM_QUALIFICATION_DATE,validate_budget)
from experiments.study_design.release_preparation import protocols
from scripts import claim_public_date as claims
from scripts import prepare_main_release as preparation


class ARMRestartProtocolContracts(unittest.TestCase):
    def calendar(self):
        return {'version':'reserved-calendar-plan-v4','campaign_id':'reserved-arm-v1',
            'execution_repository':'shravaniparsi/query-rendering-benchmark',
            'collection_dates_utc':deepcopy(ARM_COLLECTION_DATES),'qualification_dates_utc':[ARM_QUALIFICATION_DATE],
            'stopping':'fixed_days_no_effect_based_extension','qualification_amendment':deepcopy(ARM_AMENDMENT)}

    def build(self,calendar=None,today=date(2026,12,2)):
        registry={'applications':[{'id':'issue-dashboard','role':'development'},
            {'id':'inventory-reservation','role':'heldout'},{'id':'time-window-analytics','role':'heldout'}]}
        contract={'threshold_family':{'read_deadlines_ms':[50,100,250],'write_deadlines_ms':[50,100,250],
            'paint_deadlines_ms':[250,500,1000],'completion_fraction':.99,'deadline_fraction':.95,
            'scenario_names':[s.name for s in scenarios()]},'semantics':{},
            'policy':{'abstention_predicted_probability_margin':.05}}
        return protocols(self.calendar() if calendar is None else calendar,registry,contract,today=today)

    def api(self,rows=None):
        rows=deepcopy(ARM_PRIOR_CLAIMS) if rows is None else deepcopy(rows)
        for row in rows:row.setdefault('campaign','reserved-main-v2')
        api=SimpleNamespace(base='https://api.github.com/repos/shravaniparsi/query-rendering-benchmark',calls=[])
        def reference(row):
            return {'ref':'refs/tags/qualification-'+row['campaign']+'-'+row['day'],
                    'object':{'type':'tag','sha':row['claim_sha']}}
        def optional(path):
            return next((reference(row) for row in rows if path=='/git/ref/tags/qualification-'+row['campaign']+'-'+row['day']),None)
        def call(method,path,**kwargs):
            api.calls.append((method,path));self.assertEqual(method,'GET')
            if path.startswith('/git/matching-refs/tags/qualification-'):
                campaign=path.removeprefix('/git/matching-refs/tags/qualification-').removesuffix('-')
                return [reference(row) for row in rows if row['campaign']==campaign]
            if path.startswith('/git/ref/tags/'):
                result=optional(path);self.assertIsNotNone(result);return result
            row=next(row for row in rows if path=='/git/tags/'+row['claim_sha'])
            message={'collection_date_utc':row['day'],'mode':'qualification','run_attempt':'1',
                     **{key:row[key] for key in ('run_id','source_commit','release_sha256')}}
            return {'tag':'qualification-'+row['campaign']+'-'+row['day'],'message':json.dumps(message),
                    'object':{'type':'commit','sha':row['source_commit'],'url':api.base+'/git/commits/'+row['source_commit']}}
        api.call=call;api.optional=optional
        return api

    def fourth(self,day=ARM_QUALIFICATION_DATE):
        return {'campaign':'reserved-arm-v1','day':day,'claim_sha':'a'*40,'run_id':'synthetic-fourth',
                'source_commit':'b'*40,'release_sha256':'c'*64}

    def test_separate_arm_cohort_keeps_full_panels_and_scientific_contracts(self):
        value=self.build();sample=value['sample_plan']
        self.assertEqual(validate_budget(sample),4)
        self.assertEqual(sample['qualification_budget_dates_utc'],['2026-11-07','2026-11-08','2026-11-13','2026-12-03'])
        self.assertEqual(sample['execution_environment'],ARM_EXECUTION_ENVIRONMENT)
        self.assertEqual(sample['historical_cohort'],ARM_HISTORICAL_COHORT)
        self.assertTrue(set(sample['collection_dates_utc']).isdisjoint(ARM_HISTORICAL_COHORT['collection_dates_utc']))
        baseline=self.calendar();baseline.update(version='reserved-calendar-plan-v2',campaign_id='synthetic-legacy-cohort');del baseline['qualification_amendment']
        old=self.build(baseline)
        for name in ('profile_protocol','main_contexts','decision_contract'):self.assertEqual(value[name],old[name])
        for task in ('inventory','analytics'):
            panel=cells(value,task,ARM_QUALIFICATION_DATE,True)
            self.assertEqual(len(panel),66);self.assertEqual({row['rows'] for row in panel},{1000,100000})
            self.assertEqual(len(cells(value,task,ARM_COLLECTION_DATES[0])),66)

    def test_calendar_requires_exact_approval_dates_and_campaign(self):
        for change in ({'campaign_id':'reserved-main-v2'},{'qualification_dates_utc':['2026-12-04']},
                       {'qualification_dates_utc':['2026-12-03','2026-12-04']},
                       {'collection_dates_utc':ARM_COLLECTION_DATES[1:]+['2026-12-25']}):
            calendar=self.calendar();calendar.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):self.build(calendar)
        for key,value in (('approval_id','unapproved'),('total_limit',5),('prior_claims',ARM_PRIOR_CLAIMS[:2]),
                          ('additional_spending_limit',1),('previous_limit',2)):
            calendar=self.calendar();calendar['qualification_amendment'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.build(calendar)
        with self.assertRaises(ValueError):self.build(today=date(2026,12,4))

    def test_sample_cannot_reset_history_change_architecture_pool_or_replace(self):
        sample=self.build()['sample_plan']
        changes=[{'qualification_attempt_limit':n} for n in (None,2,3,5)]
        changes += [{'qualification_budget_dates_utc':['2026-12-03']},{'execution_environment':{'runner_label':'ubuntu-24.04','runner_arch':'X64'}},
            {'additional_spending_limit':1},{'replacement_attempts':True},{'qualification_excluded_from_main':False},
            {'full_qualification_cases_per_application':42},{'historical_cohort':{**ARM_HISTORICAL_COHORT,'pooled_with_new_cohort':True}},
            {'historical_cohort':{**ARM_HISTORICAL_COHORT,'original_weights_preserved':False}},
            {'collection_dates_utc':ARM_HISTORICAL_COHORT['collection_dates_utc']+ARM_COLLECTION_DATES}]
        for change in changes:
            with self.subTest(change=change),self.assertRaises(ValueError):validate_budget({**deepcopy(sample),**deepcopy(change)})

    def test_arm_campaign_cannot_drop_approval_and_downgrade_to_legacy_budget(self):
        for version in ('reserved-calendar-plan-v1','reserved-calendar-plan-v2','reserved-calendar-plan-v3'):
            calendar=self.calendar();calendar['version']=version;calendar.pop('qualification_amendment')
            with self.subTest(version=version),self.assertRaisesRegex(ValueError,'version-four'):self.build(calendar)
        for limit in (None,2,3):
            sample={'campaign_id':'reserved-arm-v1','qualification_attempt_limit':limit,
                'qualification_budget_dates_utc':['2026-12-03','2026-12-04']}
            with self.subTest(limit=limit),self.assertRaisesRegex(ValueError,'cannot downgrade'):validate_budget(sample)

    def test_fourth_claim_counts_three_real_prior_identities_without_reset(self):
        sample=self.build()['sample_plan'];api=self.api()
        with patch.object(claims,'source_correction_block',return_value=None) as correction:
            self.assertIsNone(claims.qualification_block(api,sample,ARM_QUALIFICATION_DATE,'f'*40,{'collector.py':'changed'}))
        history=correction.call_args.args[1]
        self.assertEqual([row['run_id'] for row in history],[row['run_id'] for row in ARM_PRIOR_CLAIMS])
        self.assertEqual(len(history),3)
        self.assertTrue(all(method=='GET' for method,_ in api.calls))

    def test_consumed_fourth_blocks_any_further_attempt(self):
        sample=self.build()['sample_plan'];api=self.api(ARM_PRIOR_CLAIMS+[self.fourth()])
        with patch.object(claims,'source_correction_block') as correction:
            self.assertIn('budget exhausted',claims.qualification_block(api,sample,ARM_QUALIFICATION_DATE,'f'*40,{}))
            correction.assert_not_called()

    def test_missing_extra_or_modified_historical_claim_is_rejected(self):
        sample=self.build()['sample_plan']
        changed=deepcopy(ARM_PRIOR_CLAIMS);changed[2]['run_id']='modified-third'
        extra_old={**self.fourth('2026-11-14'),'campaign':'reserved-main-v2'}
        for rows in (ARM_PRIOR_CLAIMS[:2],changed,ARM_PRIOR_CLAIMS+[extra_old],ARM_PRIOR_CLAIMS+[self.fourth('2026-12-04')]):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                claims.qualification_block(self.api(rows),sample,ARM_QUALIFICATION_DATE,'f'*40,{})

    def test_claim_namespace_race_and_unchanged_historical_source_stop(self):
        sample=self.build()['sample_plan'];api=self.api();original=api.optional
        api.optional=lambda path:None if path.endswith('2026-11-13') else original(path)
        with self.assertRaises(ValueError):claims.qualification_block(api,sample,ARM_QUALIFICATION_DATE,'f'*40,{})
        self.assertIn('already attempted',claims.qualification_block(self.api(),sample,ARM_QUALIFICATION_DATE,
            ARM_PRIOR_CLAIMS[0]['source_commit'],{}))
        with self.assertRaises(ValueError):claims.qualification_block(self.api(),sample,'2026-12-04','f'*40,{})

    def test_off_calendar_schedule_returns_false_without_any_claim_mutation(self):
        sample=self.build()['sample_plan'];api=SimpleNamespace(require_public=lambda:None)
        api.call=lambda *args,**kwargs:self.fail('off-calendar schedule must not call the claim API')
        api.optional=lambda *args,**kwargs:self.fail('off-calendar schedule must not inspect or create a date claim')
        permission=SimpleNamespace(artifacts={'sample_plan':sample},_source_sha={})
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'output';env={'GITHUB_RUN_ATTEMPT':'1','GITHUB_REPOSITORY':sample['execution_repository'],
                'GH_TOKEN':'synthetic','GITHUB_SHA':'f'*40,'QRL_FROZEN_EXECUTION_SHA':'f'*40,
                'QRL_STANDARD_TAGGED_NETWORK_APPROVED':'true','QRL_TS_CLIENT_ID':'synthetic','QRL_TS_AUDIENCE':'synthetic',
                'GITHUB_EVENT_NAME':'schedule','GITHUB_OUTPUT':str(output)}
            argv=['claim_public_date.py','--release','release/release.json','--release-sha256','a'*64,'--mode','qualification']
            with patch.dict(claims.os.environ,env,clear=True),patch.object(claims.sys,'argv',argv),\
                    patch.object(claims,'PerformancePermission',return_value=permission),patch.object(claims,'GitHub',return_value=api),\
                    patch.object(claims.subprocess,'run',return_value=SimpleNamespace(stdout='')),\
                    patch.object(claims,'datetime',SimpleNamespace(now=lambda tz:datetime(2026,12,4,tzinfo=timezone.utc))):
                claims.main();self.assertEqual(output.read_text(),'acquire=false\n')
                with patch.object(claims.sys,'argv',argv+['--day','2026-12-04']),self.assertRaises(ValueError):claims.main()

    def test_release_preparation_retains_actual_arm_host_and_rejects_wrong_architecture(self):
        for machine in ('aarch64','arm64'):
            with self.subTest(machine=machine),patch.dict(preparation.os.environ,{'RUNNER_ARCH':'ARM64'}),\
                    patch.object(preparation.platform,'system',return_value='Linux'),patch.object(preparation.platform,'machine',return_value=machine):
                self.assertEqual(preparation.preparation_architecture(self.calendar()),{'runner_arch':'ARM64','machine':machine})
        for system,arch,machine in (('Linux','X64','aarch64'),('Linux','ARM64','x86_64'),('Darwin','ARM64','arm64'),('Linux','','aarch64')):
            with self.subTest(system=system,arch=arch,machine=machine),patch.dict(preparation.os.environ,{'RUNNER_ARCH':arch}),\
                    patch.object(preparation.platform,'system',return_value=system),patch.object(preparation.platform,'machine',return_value=machine),self.assertRaises(ValueError):
                preparation.preparation_architecture(self.calendar())
        with patch.dict(preparation.os.environ,{'RUNNER_ARCH':'X64'}),patch.object(preparation.platform,'machine',return_value='x86_64'):
            for version in ('reserved-calendar-plan-v1','reserved-calendar-plan-v2','reserved-calendar-plan-v3'):
                self.assertEqual(preparation.preparation_architecture({'version':version}),{'runner_arch':'X64','machine':'x86_64'})

    def test_wrong_arm_preparation_stops_before_public_api_or_file_writes(self):
        env={'GITHUB_ACTIONS':'true','RUNNER_OS':'Linux','RUNNER_ARCH':'ARM64','GITHUB_EVENT_NAME':'workflow_dispatch',
            'GITHUB_REPOSITORY':preparation.REPO,'GITHUB_REF':'refs/heads/main',
            'GITHUB_WORKFLOW_REF':preparation.REPO+'/.github/workflows/public-release-prepare.yml@refs/heads/main',
            'QRL_CALENDAR_JSON':json.dumps(self.calendar())}
        with patch.dict(preparation.os.environ,env,clear=True),patch.object(preparation.sys,'argv',['prepare_main_release.py']),\
                patch.object(preparation.platform,'system',return_value='Linux'),patch.object(preparation.platform,'python_version',return_value='3.12.15'),\
                patch.object(preparation.platform,'machine',return_value='x86_64'),patch.object(preparation,'GitHub') as api,patch.object(preparation,'write') as write:
            with self.assertRaisesRegex(ValueError,'actual native ARM64'):preparation.main()
            api.assert_not_called();write.assert_not_called()


if __name__=='__main__':unittest.main()
