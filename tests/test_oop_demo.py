"""第 6 课：继承、抽象接口、鸭子类型、dataclass、MRO、访问控制。"""
import pytest

import oop_demo as m


def test_inheritance_and_super():
    dog = m.Dog("旺财")
    assert dog.speak() == "旺财: 汪汪"
    assert dog.speak_parent() == "旺财 叫了一声"


def test_abstract_class_enforces_contract():
    with pytest.raises(TypeError):
        m.Shape()                       # 未实现 area() 不能实例化
    with pytest.raises(TypeError):
        m.Drawable()
    assert m.Circle(2).area() == pytest.approx(12.56)
    assert m.Button().draw() == "画一个按钮"


def test_virtual_dispatch_and_duck_typing():
    assert m.call(m.Base()) == "Base.f"
    assert m.call(m.Derived()) == "Derived.f"
    assert m.make_quack(m.Duck()) == "嘎嘎"
    assert m.make_quack(m.Person()) == "学鸭子叫"


def test_dataclass_equality_and_frozen():
    assert m.Point(1, 2) == m.Point(1, 2)
    assert m.Point(1, 2) != m.Point(2, 3)
    with pytest.raises(Exception):
        m.FrozenPoint(3, 4).x = 9       # frozen=True 不可变


def test_mro_and_name_mangling():
    assert m.C().who() == "A"           # 括号左边优先
    assert [cls.__name__ for cls in m.C.__mro__] == ["C", "A", "B", "object"]
    a = m.Access()
    assert a.public_v == 1
    assert a._protected_v == 2
    assert not hasattr(a, "__private_v")
    assert a._Access__private_v == 3
