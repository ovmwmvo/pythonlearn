# practice/oop_demo.py
# Python 面向对象 vs Java/C++ 对照示例
# 运行：.venv/Scripts/python.exe practice/oop_demo.py

from abc import ABC, abstractmethod
from dataclasses import dataclass


print("=== 1. 继承 + super() + 方法重写 ===")

# Java: class Animal { String name; Animal(String n){this.name=n;} void speak(){} }
class Animal:
    def __init__(self, name):          # ≈ Java 构造器
        self.name = name               # ≈ this.name = name；属性不用预先声明

    def speak(self):
        return f"{self.name} 叫了一声"


# Java: class Dog extends Animal { Dog(String n){super(n);} void speak(){...} }
class Dog(Animal):                     # 括号里写父类，不用 extends
    def __init__(self, name):
        super().__init__(name)         # ≈ Java 的 super(name)

    def speak(self):                   # 重写：同名即覆盖，不用 @Override
        return f"{self.name}: 汪汪"

    def speak_parent(self):
        return super().speak()         # 显式调父类版本 ≈ Java super.speak()


dog = Dog("旺财")
print(dog.speak())                     # 子类版本
print(dog.speak_parent())              # 父类版本


print("\n=== 2. 抽象类 / 接口（abc 模块）===")

# Java: abstract class Shape { abstract double area(); void info(){} }
class Shape(ABC):                      # 继承 ABC 才成为抽象类
    @abstractmethod                    # ≈ Java 的 abstract
    def area(self):
        pass                           # 只声明不实现

    def info(self):                    # 普通方法，子类直接继承
        return "我是一个图形"


class Circle(Shape):
    def __init__(self, r):
        self.r = r

    def area(self):                    # 必须实现，否则实例化时报 TypeError
        return 3.14 * self.r ** 2


print(Circle(2).info(), "面积=", Circle(2).area())


# 接口 = 所有方法都抽象的 ABC
# Java: interface Drawable { void draw(); }
class Drawable(ABC):
    @abstractmethod
    def draw(self):
        pass


class Button(Drawable):                # ≈ Java implements Drawable
    def draw(self):
        return "画一个按钮"


print(Button().draw())

# 验证强制契约：不实现抽象方法不能实例化
try:
    class BadShape(Shape):
        pass
    BadShape()
except TypeError as e:
    print("BadShape 未实现 area() →", type(e).__name__)


print("\n=== 3. 虚函数：Python 天生就有 ===")

# C++: virtual void f() —— Python 不用写 virtual，所有方法都可被重写
class Base:
    def f(self):
        return "Base.f"


class Derived(Base):
    def f(self):                       # 自动覆盖，多态生效
        return "Derived.f"


def call(obj):                         # 传入谁就调谁的版本
    return obj.f()


print(call(Base()))
print(call(Derived()))                 # 这就是虚函数的效果，无需关键字


print("\n=== 4. 鸭子类型：不继承也能当接口用 ===")

# Java 要求 implements；Python 只要"有这个方法"就能用
class Duck:
    def quack(self):
        return "嘎嘎"


class Person:                          # 没有继承任何接口
    def quack(self):
        return "学鸭子叫"


def make_quack(x):
    return x.quack()                   # 不检查类型，只管方法在不在


print(make_quack(Duck()))
print(make_quack(Person()))


print("\n=== 5. 结构体：@dataclass ===")

# C++: struct Point { int x, y; };
@dataclass
class Point:
    x: int
    y: int
    # 自动生成 __init__ / __repr__ / __eq__，不用手写


p1 = Point(1, 2)
p2 = Point(1, 2)
print(p1)                              # 自带好看的打印格式
print("p1 == p2 ?", p1 == p2)          # 自带相等比较


@dataclass(frozen=True)                # 不可变，类似 const
class FrozenPoint:
    x: int
    y: int


print(FrozenPoint(3, 4))


print("\n=== 6. 多继承与 MRO（Java 没有）===")

class A:
    def who(self):
        return "A"


class B:
    def who(self):
        return "B"


class C(A, B):                         # 同时继承两个
    pass


print("C().who() =", C().who())        # 从左往右找，A 优先
print("MRO =", [cls.__name__ for cls in C.__mro__])


print("\n=== 7. 访问控制：靠约定，没有 private ===")

class Access:
    public_v = 1                       # 公开
    _protected_v = 2                   # 约定"内部用"，仍可访问
    __private_v = 3                    # 名称改写，仍可绕过

    def show(self):
        return self.__private_v


a = Access()
print("public:", a.public_v)
print("_protected:", a._protected_v)
print("_Access__private:", a._Access__private_v)   # 改写后的真实名字
