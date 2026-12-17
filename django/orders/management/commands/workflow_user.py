import getpass
import sys

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from orders.workflow_services import OPERATOR, REVIEWER

ROLES = {"operator": OPERATOR, "reviewer": REVIEWER}


class Command(BaseCommand):
    help = "创建本机订单异常处理专用账号"

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("role", choices=ROLES)
        parser.add_argument("--password-stdin", action="store_true")

    @transaction.atomic
    def handle(self, username, role, password_stdin, **options):
        role_name = ROLES[role]
        model = get_user_model()
        group, _ = Group.objects.get_or_create(name=role_name)
        user = model.objects.filter(username=username).first()
        if user and (
            user.is_staff
            or user.is_superuser
            or set(user.groups.values_list("name", flat=True)) != {role_name}
        ):
            raise CommandError("账号已存在且角色不同，请用其他用户名")
        if password_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("输入密码（至少 16 位） ")
            if password != getpass.getpass("再次输入密码 "):
                raise CommandError("两次输入的密码不同")
        if len(password) < 16:
            raise CommandError("密码须至少 16 位")
        if user is None:
            user = model.objects.create_user(
                username=username, password=password
            )
            user.groups.add(group)
        elif not user.check_password(password):
            user.set_password(password)
            user.save(update_fields=["password"])
        self.stdout.write(self.style.SUCCESS(f"{username} 已就绪"))
