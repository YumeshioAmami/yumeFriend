pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositories {
        exclusiveContent {
            forRepository { maven { url = uri("build/yumeCore-maven") } }
            filter { includeGroup("com.yume") }
        }
        google()
        mavenCentral()
    }
}

rootProject.name = "yumeFriend"
include(":app")
