from app.services.advice import quality

ID = 'd498a08d-0e67-4800-a678-c3c6eacfd786'
OTHER = 'ec75c6b6-8ae6-4650-8595-01e181bd7eb3'


def check(expected, precondition='已登录', step='保存配置', evidence=''):
    return quality(dict(precondition=precondition, steps=[dict(step=step, expected=expected)]), evidence)


def test_config_ids_in_preconditions_are_not_numeric_rules():
    assert check('保存成功，Client ID显示为' + ID, '使用Client ID=' + ID) == []


def test_whole_id_mismatch_is_one_warning_not_digit_fragments():
    result = check('Client ID=' + OTHER, 'Client ID=' + ID)
    assert len(result) == 1 and '配置标识' in result[0]
    assert '预期数值' not in result[0]


def test_uuid_case_and_typographic_hyphen():
    assert check('Client ID=' + ID.upper().replace('-', '–'), evidence=ID) == []


def test_business_numbers_still_checked_next_to_uuid():
    result = check('Client ID=' + ID + '，30秒超时，最多重试3次', 'Client ID=' + ID)
    assert len(result) == 2
    assert any('数值 30 ' in x for x in result)
    assert any('数值 3 ' in x for x in result)


def test_evidence_step_and_precondition_support_numeric_values():
    assert check('最多3次，30秒，收费12.5元', '最多3次', '等待30秒', '收费12.5元') == []


def test_id_fragments_cannot_authorise_business_number():
    assert any('数值 4800 ' in x for x in check('金额4800元', 'Client ID=' + ID))
