package com.team6.idp

import android.app.Application
import com.team6.idp.di.AppContainer

class IdpApplication : Application() {
    val container: AppContainer by lazy { AppContainer(this) }
}
