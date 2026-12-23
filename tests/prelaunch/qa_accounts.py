#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上线前测试账号口令加载器。

口令只从环境变量读取，不写入仓库或测试产物。
需要：WB_QA_BOSS_CODE、WB_QA_MEMBER_A_CODE、WB_QA_MEMBER_B_CODE、WB_QA_MEMBER_C_CODE。
姓名可用 *_NAME 覆盖；默认值仅用于本项目的现有测试账号。
"""
import os


def account(default_name, env_prefix):
    code = os.environ.get(env_prefix + "_CODE", "").strip()
    if not code:
        raise SystemExit(
            f"缺少环境变量 {env_prefix}_CODE。请在本地 shell 设置 QA 账号口令后再运行；"
            "不要把口令写进脚本或提交到仓库。"
        )
    name = os.environ.get(env_prefix + "_NAME", default_name).strip() or default_name
    return name, code
