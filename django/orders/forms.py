from decimal import Decimal

from django import forms
from django.core import signing
from django.forms import formset_factory

from .models import Order

CATALOG_SELECTION_SALT = "orders.catalog-selection.sitem-code"


class OrderSearch(forms.Form):
    order_no = forms.UUIDField(label="订单号", required=False)
    status = forms.ChoiceField(
        label="状态",
        required=False,
        choices=[("", "全部状态"), *Order.Status.choices],
    )


class HistorySearch(forms.Form):
    order_no = forms.CharField(label="订单号", max_length=14, required=False)
    state_code = forms.RegexField(
        label="状态码",
        regex=r"^[0-9]{2}$",
        max_length=2,
        required=False,
        error_messages={"invalid": "请输入两位状态码，例如 20。"},
    )


class OrderSubmission(forms.Form):
    submission_token = forms.UUIDField(widget=forms.HiddenInput)


class ProductSearch(forms.Form):
    q = forms.CharField(
        label="商品关键词",
        max_length=68,
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "输入商品编码、名称、型号或品牌"}
        ),
    )
    page = forms.IntegerField(required=False, min_value=1, max_value=100000)


class LineForm(forms.Form):
    sku = forms.CharField(
        label="商品编码",
        max_length=8,
        widget=forms.TextInput(attrs={"readonly": True}),
        error_messages={"required": "请从商品库搜索并选择商品。"},
    )
    catalog_selection = forms.CharField(
        max_length=1024,
        widget=forms.HiddenInput,
        error_messages={"required": "请从商品库选择商品。"},
    )
    quantity = forms.IntegerField(label="数量", min_value=1, max_value=9999)
    unit_price = forms.DecimalField(
        label="单价（元）",
        min_value=Decimal("0"),
        max_digits=10,
        decimal_places=2,
    )

    def clean(self):
        data = super().clean()
        selection = data.pop("catalog_selection", "")
        if not selection:
            return data
        try:
            sku, name = signing.loads(selection, salt=CATALOG_SELECTION_SALT)
        except signing.BadSignature:
            self.add_error(
                "catalog_selection", "商品选择无效，请重新搜索并选择。"
            )
            return data
        if data.get("sku") != sku:
            self.add_error(
                "catalog_selection", "商品编码已更改，请重新选择商品。"
            )
        else:
            data["item_name"] = name
            data["catalog_verified"] = True
        return data


OrderLines = formset_factory(
    LineForm,
    extra=0,
    min_num=1,
    validate_min=True,
    max_num=20,
    validate_max=True,
    absolute_max=20,
)


class QuestionForm(forms.Form):
    question = forms.CharField(
        label="你的问题",
        max_length=400,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "例如：状态码 20 的订单有多少，合计多少？",
            }
        ),
    )
