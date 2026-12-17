import re
from uuid import UUID

from django import forms

from .models import ExceptionCase


class CaseForm(forms.Form):
    case_id = forms.UUIDField(widget=forms.HiddenInput)
    source = forms.ChoiceField(
        label="订单来源",
        choices=ExceptionCase.Source.choices,
    )
    order_no = forms.CharField(label="订单号", max_length=36)
    category = forms.ChoiceField(
        label="异常类型",
        choices=ExceptionCase.Category.choices,
    )
    note = forms.CharField(
        label="备注（仅本机可见）",
        max_length=1000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean(self):
        data = super().clean()
        source, number = data.get("source"), data.get("order_no")
        if source and number:
            if source == ExceptionCase.Source.HISTORY:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,14}", number):
                    self.add_error("order_no", "请输入有效的历史订单号。")
            else:
                try:
                    data["order_no"] = str(UUID(number))
                except ValueError:
                    self.add_error("order_no", "请输入开发库订单的 UUID。")
        return data


class ReviewForm(forms.Form):
    decision = forms.ChoiceField(
        label="复核结论",
        choices=[("approve", "批准取消"), ("reject", "驳回")],
    )
    note = forms.CharField(
        label="复核意见",
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
