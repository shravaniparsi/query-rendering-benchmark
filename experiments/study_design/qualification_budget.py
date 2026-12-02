"""Bounded author-approved qualification histories; prior attempts never reset."""
from copy import deepcopy
from datetime import date,timedelta
from .decision import require

PRIOR_CLAIMS=[
    {'day':'2026-11-07','claim_sha':'96f47c96f80cb9989d1a91c2e099c3e1b34210a8','run_id':'42389365574',
     'source_commit':'d1c627fdb43e8e1564ad32b5d8e7dba02c3b59ab','release_sha256':'ebe26c7b74e24e898e1f0484e4ce4db35f9dc490e03f5f74ff1cae2fb858fbd0'},
    {'day':'2026-11-08','claim_sha':'09f162d6d38fe0e4f6361bf5bd49c75aac86feb0','run_id':'42500110887',
     'source_commit':'f9d4f32f02115f18c14652eba447f28fa2a7fbdb','release_sha256':'33f3db86ce92d432de6299fbec1ab7d2f10df91b97fcf9008422c4c7d1597ca5'},
]
AMENDMENT={'version':'one-extra-qualification-amendment-v1','approval_id':'author-approved-extra-qualification-2026-11-11',
    'previous_limit':2,'total_limit':3,'additional_attempts':1,'prior_claims':PRIOR_CLAIMS}

ARM_PRIOR_CLAIMS=deepcopy(PRIOR_CLAIMS)+[
    {'day':'2026-11-13','claim_sha':'f452a99dcf74b541ddd32e2a13f43c0caff12f50','run_id':'43473084067',
     'source_commit':'bbb0dfdf1209eb77201c4823ec4edbce5240ecf4','release_sha256':'02e15de76ae6c4b62b10693d7e615a4d2b46fd80c7710671e346fe6dccb2666c'},
]
ARM_QUALIFICATION_DATE='2026-12-03'
ARM_COLLECTION_DATES=[(date(2026,12,5)+timedelta(days=i)).isoformat() for i in range(20)]
ARM_EXECUTION_ENVIRONMENT={'runner_label':'ubuntu-24.04-arm','runner_arch':'ARM64'}
ARM_HISTORICAL_COHORT={'campaign_id':'reserved-main-v2',
    'source_commit':ARM_PRIOR_CLAIMS[-1]['source_commit'],'release_sha256':ARM_PRIOR_CLAIMS[-1]['release_sha256'],
    'collection_dates_utc':[(date(2026,11,15)+timedelta(days=i)).isoformat() for i in range(20)],
    'original_weights_preserved':True,'original_outcomes_preserved':True,
    'pooled_with_new_cohort':False,'replacement_dates_permitted':False}
ARM_AMENDMENT={'version':'one-extra-arm-qualification-amendment-v1','approval_id':'author-approved-arm-restart-20261201',
    'previous_limit':3,'total_limit':4,'additional_attempts':1,'prior_campaign_id':'reserved-main-v2',
    'prior_claims':ARM_PRIOR_CLAIMS,'new_campaign_id':'reserved-arm-v1',
    'qualification_date_utc':ARM_QUALIFICATION_DATE,'collection_dates_utc':ARM_COLLECTION_DATES,
    'execution_environment':ARM_EXECUTION_ENVIRONMENT,'additional_spending_limit':0,
    'historical_cohort':ARM_HISTORICAL_COHORT}


def amendment(value,campaign):
    require(campaign=='reserved-main-v2' and value==AMENDMENT,'approved amendment must preserve the same campaign, both exact claims and total cap three')
    return deepcopy(value)


def arm_amendment(value,campaign):
    require(campaign=='reserved-arm-v1' and value==ARM_AMENDMENT,
        'approved ARM amendment requires the exact three prior claims, separate fixed cohort and total cap four')
    return deepcopy(value)


def validate_budget(sample):
    limit=sample.get('qualification_attempt_limit')
    require(sample.get('campaign_id')!='reserved-arm-v1' or limit==4,
        'ARM campaign cannot downgrade or remove its approved four-attempt history')
    if limit is None:
        require('qualification_amendment' not in sample and sample.get('qualification_date_mode')!='complete_profile_and_loaded_full_panel','full qualification requires its bounded attempt history')
        return None
    days=sample['qualification_budget_dates_utc']
    require(type(limit) is int and isinstance(days,list) and days==sorted(set(days))
        and all(isinstance(day,str) and date.fromisoformat(day).isoformat()==day for day in days),'ordered bounded qualification history required')
    if limit==2:
        require(len(days)==2 and 'qualification_amendment' not in sample,'fixed two-date qualification budget required')
    elif limit==4:
        arm_amendment(sample.get('qualification_amendment'),sample.get('campaign_id'))
        require(days==[row['day'] for row in ARM_PRIOR_CLAIMS]+[ARM_QUALIFICATION_DATE]
            and sample.get('qualification_dates_utc')==[ARM_QUALIFICATION_DATE],
            'ARM restart preserves all three consumed dates and authorizes only December 3')
        require(sample.get('collection_dates_utc')==ARM_COLLECTION_DATES and sample.get('day_count')==20
            and sample.get('historical_cohort')==ARM_HISTORICAL_COHORT,
            'ARM cohort must remain separate with its exact twenty dates and original cohort preserved')
        require(sample.get('execution_environment')==ARM_EXECUTION_ENVIRONMENT and sample.get('additional_spending_limit')==0,
            'approved free ARM execution environment required')
        require(sample.get('qualification_date_mode')=='complete_profile_and_loaded_full_panel'
            and sample.get('full_qualification_cases_per_application')==66 and sample.get('qualification_excluded_from_main') is True
            and sample.get('replacement_attempts') is False,'full qualification excluded from main; no replacement attempts')
    else:
        require(limit==3 and len(days)==3,'only the original two-attempt cap or approved total cap three is permitted')
        amendment(sample.get('qualification_amendment'),sample.get('campaign_id'))
        scheduled=sample.get('qualification_dates_utc')
        require(isinstance(scheduled,list) and len(scheduled)==1 and scheduled[0]>PRIOR_CLAIMS[-1]['day']
            and days==[r['day'] for r in PRIOR_CLAIMS]+scheduled,'exactly one additional date and both original consumed dates required')
        require(sample.get('day_count')==20 and sample.get('qualification_date_mode')=='complete_profile_and_loaded_full_panel','amendment preserves twenty main dates and full qualification')
    return limit
