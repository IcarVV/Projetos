class FormSubmit {

    constructor(settings) {
        this.settings = settings;
        this.form = document.querySelector(settings.form);
        this.status = document.querySelector(settings.status);

        if (this.form) {
            this.url = this.form.getAttribute('action');
        }

        this.sendForm = this.sendForm.bind(this);
    }

    displaySuccess() {
        this.form.innerHTML = this.settings.success;
        if (this.status) this.status.hidden = true;
    }

    // Mantém o formulário e o que a pessoa digitou; só mostra o aviso.
    displayError(button) {
        if (this.status) {
            this.status.textContent = this.settings.error;
            this.status.hidden = false;
            this.status.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
        button.disabled = false;
        button.innerText = 'Enviar';
    }

    async sendForm(event) {
        event.preventDefault();

        const button = this.form.querySelector('[data-button]');

        if (!this.form.checkValidity()) {
            this.form.reportValidity();
            return;
        }

        button.disabled = true;
        button.innerText = 'Enviando...';
        if (this.status) this.status.hidden = true;

        try {
            const response = await fetch(this.url, {
                method: 'POST',
                headers: { 'Accept': 'application/json' },
                body: new FormData(this.form)
            });

            // O FormSubmit pode responder 200 com success: "false"
            const data = await response.json().catch(() => ({}));
            const ok = response.ok && data.success !== 'false' && data.success !== false;

            if (!ok) throw new Error(data.message || 'Falha no envio');

            this.displaySuccess();

        } catch (error) {
            this.displayError(button);
        }
    }

    init() {
        if (this.form) {
            this.form.addEventListener('submit', this.sendForm);
        }
        return this;
    }
}

const formSubmit = new FormSubmit({
    form: '[data-form]',
    status: '#formStatus',
    success: '<div class="voltar"><a href="/Formulario/">_voltar</a></div><br><div class="success"><h1>Mensagem enviada com sucesso!</h1></div>',
    error: 'Não foi possível enviar a mensagem. Confira sua conexão e tente novamente — o que você escreveu foi mantido.'
});

formSubmit.init();
